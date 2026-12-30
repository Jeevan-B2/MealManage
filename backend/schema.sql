CREATE TABLE users (
    id BIGSERIAL PRIMARY KEY,
    full_name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('owner', 'customer')),
    phone TEXT,
    address TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE users ADD COLUMN IF NOT EXISTS address TEXT;

CREATE TABLE meals (
    id BIGSERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    meal_type TEXT NOT NULL CHECK (meal_type IN ('lunch', 'dinner')),
    price NUMERIC(10, 2) NOT NULL CHECK (price >= 0),
    description TEXT NOT NULL DEFAULT '',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE menus (
    id BIGSERIAL PRIMARY KEY,
    menu_date DATE NOT NULL,
    meal_id BIGINT NOT NULL REFERENCES meals(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (menu_date, meal_id)
);

CREATE TABLE subscriptions (
    id BIGSERIAL PRIMARY KEY,
    customer_id BIGINT NOT NULL REFERENCES users(id),
    start_date DATE NOT NULL,
    end_date DATE,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'paused', 'cancelled', 'expired')),
    balance NUMERIC(10, 2) NOT NULL DEFAULT 0 CHECK (balance >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (end_date IS NULL OR end_date >= start_date)
);

CREATE TABLE subscription_meals (
    id BIGSERIAL PRIMARY KEY,
    subscription_id BIGINT NOT NULL REFERENCES subscriptions(id) ON DELETE CASCADE,
    meal_id BIGINT NOT NULL REFERENCES meals(id),
    weekday SMALLINT NOT NULL CHECK (weekday BETWEEN 0 AND 6),
    UNIQUE (subscription_id, weekday, meal_id)
);

CREATE TABLE skips (
    id BIGSERIAL PRIMARY KEY,
    subscription_id BIGINT NOT NULL REFERENCES subscriptions(id) ON DELETE CASCADE,
    skip_date DATE NOT NULL,
    reason TEXT,
    requested_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (subscription_id, skip_date)
);

CREATE TABLE deliveries (
    id BIGSERIAL PRIMARY KEY,
    subscription_id BIGINT NOT NULL REFERENCES subscriptions(id),
    meal_id BIGINT NOT NULL REFERENCES meals(id),
    delivery_date DATE NOT NULL,
    status TEXT NOT NULL DEFAULT 'scheduled'
        CHECK (status IN ('scheduled', 'delivered', 'missed', 'cancelled')),
    delivered_at TIMESTAMPTZ,
    UNIQUE (subscription_id, meal_id, delivery_date)
);

CREATE TABLE payments (
    id BIGSERIAL PRIMARY KEY,
    subscription_id BIGINT NOT NULL REFERENCES subscriptions(id),
    amount NUMERIC(10, 2) NOT NULL CHECK (amount <> 0),
    payment_method TEXT,
    payment_reference TEXT UNIQUE,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'completed', 'failed', 'refunded', 'success')),
    paid_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE statements (
    id BIGSERIAL PRIMARY KEY,
    subscription_id BIGINT NOT NULL REFERENCES subscriptions(id),
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    meals_delivered INTEGER NOT NULL DEFAULT 0 CHECK (meals_delivered >= 0),
    amount NUMERIC(10, 2) NOT NULL DEFAULT 0 CHECK (amount >= 0),
    refund_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (refund_status IN ('pending', 'refunded')),
    balance_remaining NUMERIC(10, 2) NOT NULL DEFAULT 0
        CHECK (balance_remaining >= 0),
    generated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (subscription_id, period_start, period_end),
    CHECK (period_end >= period_start)
);

CREATE TABLE subscription_pauses (
    id BIGSERIAL PRIMARY KEY,
    subscription_id BIGINT NOT NULL REFERENCES subscriptions(id) ON DELETE CASCADE,
    pause_start DATE NOT NULL,
    reason TEXT,
    resumed_on DATE,
    terminated_at DATE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE notifications (
    id BIGSERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    is_read BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_subscriptions_customer_status
    ON subscriptions (customer_id, status);
CREATE INDEX idx_subscription_meals_subscription
    ON subscription_meals (subscription_id);
CREATE INDEX idx_skips_subscription_date
    ON skips (subscription_id, skip_date);
CREATE INDEX idx_deliveries_subscription_date
    ON deliveries (subscription_id, delivery_date);
CREATE INDEX idx_deliveries_status_date
    ON deliveries (status, delivery_date);
CREATE INDEX idx_payments_subscription_created
    ON payments (subscription_id, created_at);
CREATE INDEX idx_statements_subscription_period
    ON statements (subscription_id, period_start, period_end);
CREATE INDEX idx_subscription_pauses_active
    ON subscription_pauses (subscription_id, resumed_on, terminated_at);
CREATE INDEX idx_notifications_user_unread
    ON notifications (user_id, created_at DESC)
    WHERE is_read = FALSE;

CREATE VIEW v_subscription_consumption AS
SELECT
    s.id AS subscription_id,
    s.customer_id,
    COUNT(d.id)::INTEGER AS meals_delivered,
    COALESCE(SUM(m.price), 0)::NUMERIC(10, 2) AS amount_consumed,
    MAX(d.delivery_date) AS last_delivery_date
FROM subscriptions AS s
LEFT JOIN deliveries AS d
    ON d.subscription_id = s.id AND d.status = 'delivered'
LEFT JOIN meals AS m ON m.id = d.meal_id
GROUP BY s.id, s.customer_id;

CREATE FUNCTION trg_skip_cutoff()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    cutoff_at TIMESTAMP;
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.skip_date = OLD.skip_date THEN
        RETURN NEW;
    END IF;
    cutoff_at := NEW.skip_date::TIMESTAMP - INTERVAL '1 day' + INTERVAL '20 hours';
    IF NOW() > cutoff_at THEN
        RAISE EXCEPTION 'Skip requests must be submitted by 8:00 PM the previous day'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_skip_cutoff
BEFORE INSERT OR UPDATE ON skips
FOR EACH ROW
EXECUTE FUNCTION trg_skip_cutoff();

CREATE PROCEDURE generate_statements()
LANGUAGE plpgsql
AS $$
#variable_conflict use_column
DECLARE
    period_start DATE := (DATE_TRUNC('month', CURRENT_DATE) - INTERVAL '1 month')::DATE;
    period_end DATE := (DATE_TRUNC('month', CURRENT_DATE) - INTERVAL '1 day')::DATE;
BEGIN
    INSERT INTO statements (
        subscription_id,
        period_start,
        period_end,
        meals_delivered,
        amount,
        balance_remaining
    )
    SELECT
        d.subscription_id,
        period_start,
        period_end,
        COUNT(*)::INTEGER,
        COALESCE(SUM(m.price), 0)::NUMERIC(10, 2),
        COALESCE(SUM(m.price), 0)::NUMERIC(10, 2)
    FROM deliveries AS d
    JOIN meals AS m ON m.id = d.meal_id
    WHERE d.status = 'delivered'
      AND d.delivery_date BETWEEN period_start AND period_end
    GROUP BY d.subscription_id
    ON CONFLICT (subscription_id, period_start, period_end)
    DO UPDATE SET
        meals_delivered = EXCLUDED.meals_delivered,
        amount = EXCLUDED.amount,
        balance_remaining = CASE
            WHEN statements.refund_status = 'refunded'
                THEN statements.balance_remaining
            ELSE EXCLUDED.balance_remaining
        END,
        generated_at = NOW();
END;
$$;

CREATE PROCEDURE process_pauses()
LANGUAGE plpgsql
AS $$
BEGIN
    UPDATE subscription_pauses
    SET terminated_at = CURRENT_DATE
    WHERE resumed_on IS NULL
      AND terminated_at IS NULL
      AND pause_start + 9 < CURRENT_DATE;

    UPDATE subscriptions AS s
    SET status = 'paused'
    WHERE s.status = 'active'
      AND EXISTS (
          SELECT 1
          FROM subscription_pauses AS p
          WHERE p.subscription_id = s.id
            AND p.resumed_on IS NULL
            AND p.terminated_at IS NULL
            AND p.pause_start <= CURRENT_DATE
      );

    UPDATE subscriptions AS s
    SET status = 'active'
    WHERE s.status = 'paused'
      AND NOT EXISTS (
          SELECT 1
          FROM subscription_pauses AS p
          WHERE p.subscription_id = s.id
            AND p.resumed_on IS NULL
            AND p.terminated_at IS NULL
            AND p.pause_start <= CURRENT_DATE
      );
END;
$$;
