CREATE TABLE IF NOT EXISTS users (
    id_user SERIAL PRIMARY KEY,
    username VARCHAR(50) UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role VARCHAR(10) NOT NULL CHECK (role IN ('admin','cashier')),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS categories (
    id_category SERIAL PRIMARY KEY,
    category_name VARCHAR(100) UNIQUE NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    id_product SERIAL PRIMARY KEY,
    id_category INT REFERENCES categories(id_category) ON DELETE RESTRICT,
    product_name VARCHAR(150) NOT NULL,
    selling_price NUMERIC(14,2) NOT NULL CHECK (selling_price >= 0)
);

CREATE TABLE IF NOT EXISTS suppliers (
    id_supplier SERIAL PRIMARY KEY,
    supplier_name VARCHAR(150) NOT NULL,
    phone VARCHAR(30)
);

CREATE TABLE IF NOT EXISTS purchases (
    id_purchase SERIAL PRIMARY KEY,
    id_supplier INT NOT NULL REFERENCES suppliers(id_supplier),
    id_user INT NOT NULL REFERENCES users(id_user),
    purchase_date TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS product_batches (
    id_batch SERIAL PRIMARY KEY,
    id_product INT NOT NULL REFERENCES products(id_product),
    id_purchase INT NOT NULL REFERENCES purchases(id_purchase),
    expiry_date DATE NOT NULL,
    initial_stock INT NOT NULL CHECK (initial_stock >= 0),
    remaining_stock INT NOT NULL CHECK (remaining_stock >= 0)
);

CREATE TABLE IF NOT EXISTS discount_rules (
    id_rule SERIAL PRIMARY KEY,
    id_product INT NOT NULL REFERENCES products(id_product) ON DELETE CASCADE,
    min_days INT NOT NULL CHECK (min_days >= 0),
    max_days INT NOT NULL CHECK (max_days >= min_days),
    discount_percent NUMERIC(5,2) NOT NULL CHECK (discount_percent BETWEEN 0 AND 100)
);

CREATE TABLE IF NOT EXISTS sales (
    id_sale SERIAL PRIMARY KEY,
    id_user INT NOT NULL REFERENCES users(id_user),
    sale_date TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    total NUMERIC(14,2) NOT NULL CHECK (total >= 0),
    payment_method VARCHAR(20) NOT NULL DEFAULT 'cash'
        CHECK (payment_method IN ('qris','transfer','cash'))
);

CREATE TABLE IF NOT EXISTS sale_details (
    id_detail SERIAL PRIMARY KEY,
    id_sale INT NOT NULL REFERENCES sales(id_sale),
    id_batch INT NOT NULL REFERENCES product_batches(id_batch),
    quantity INT NOT NULL CHECK (quantity > 0),
    discount NUMERIC(14,2) NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS stock_movements (
    id_movement SERIAL PRIMARY KEY,
    id_batch INT NOT NULL REFERENCES product_batches(id_batch),
    movement_type VARCHAR(20) NOT NULL CHECK (movement_type IN ('IN','OUT','EXPIRED','ADJUSTMENT')),
    quantity INT NOT NULL CHECK (quantity >= 0),
    notes TEXT,
    movement_date TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_batches_expiry ON product_batches(expiry_date);
CREATE INDEX IF NOT EXISTS idx_sales_date ON sales(sale_date);


-- Migrasi aman untuk database lama yang tabel sales-nya sudah dibuat.
ALTER TABLE sales
ADD COLUMN IF NOT EXISTS payment_method VARCHAR(20) NOT NULL DEFAULT 'cash';
ALTER TABLE sales ALTER COLUMN payment_method SET DEFAULT 'cash';
UPDATE sales SET payment_method = 'cash' WHERE payment_method IS NULL;
ALTER TABLE sales ALTER COLUMN payment_method SET NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'sales_payment_method_check'
          AND conrelid = 'sales'::regclass
    ) THEN
        ALTER TABLE sales
        ADD CONSTRAINT sales_payment_method_check
        CHECK (payment_method IN ('qris','transfer','cash'));
    END IF;
END $$;
