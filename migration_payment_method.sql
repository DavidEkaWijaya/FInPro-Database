-- Jalankan satu kali pada database lama sebelum menjalankan aplikasi revisi.
ALTER TABLE sales
ADD COLUMN IF NOT EXISTS payment_method VARCHAR(20) NOT NULL DEFAULT 'cash';
ALTER TABLE sales ALTER COLUMN payment_method SET DEFAULT 'cash';
UPDATE sales SET payment_method = 'cash' WHERE payment_method IS NULL;
ALTER TABLE sales ALTER COLUMN payment_method SET NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'sales_payment_method_check'
          AND conrelid = 'sales'::regclass
    ) THEN
        ALTER TABLE sales
        ADD CONSTRAINT sales_payment_method_check
        CHECK (payment_method IN ('qris', 'transfer', 'cash'));
    END IF;
END $$;
