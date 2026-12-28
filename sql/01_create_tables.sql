/*
   Creates the schema, the raw landing table and the reference table of
   non-merchandise stock codes. Tested on PostgreSQL 18.4.

   HOW TO LOAD THE ACTUAL DATASET (PostgreSQL cannot read .xlsx directly)
   1. Run this script:
        psql -d returns_spike -f sql/01_create_tables.sql
   2. Load both yearly sheets of online_retail_II.xlsx. Either
      a) stream them straight from the workbook (no intermediate file):
           python src/load_postgres.py --dbname returns_spike
         (connection settings also come from PGHOST / PGPORT / PGUSER /
          PGPASSWORD, as for psql), or
      b) write a CSV and load it yourself, e.g. from pgAdmin or psql:
           python src/load_postgres.py --csv-only
           \copy retail.raw_transactions FROM 'data/raw_csv/raw_transactions.csv'
                 WITH (FORMAT csv, HEADER true, ENCODING 'UTF8')
   3. Run 02 ... 08 in order (src/run_sql.py does steps 1-3 and exports the
      results used to cross-check the Python pipeline).

   The CSV has the eight source columns plus source_sheet / source_row, which
   record exactly where each row came from in the workbook.
*/

CREATE SCHEMA IF NOT EXISTS retail;
SET search_path TO retail, public;

DROP TABLE IF EXISTS retail.raw_transactions CASCADE;
CREATE TABLE retail.raw_transactions (
    source_sheet  text          NOT NULL,   -- 'Year 2009-2010' or 'Year 2010-2011'
    source_row    integer       NOT NULL,   -- Excel row number (header = row 1)
    invoice       varchar(10)   NOT NULL,   -- text: keeps the 'C' / 'A' prefixes
    stock_code    varchar(20)   NOT NULL,   -- text: codes mix digits and letters
    description   text,
    quantity      integer,                  -- negative on cancellations / adjustments
    invoice_date  timestamp,                -- local UK time; no time zone in source
    price         numeric(10,3),            -- GBP per unit; source has <= 3 decimals
    customer_id   integer,                  -- NULL when the source cell is blank
    country       text,
    CONSTRAINT pk_raw_transactions PRIMARY KEY (source_sheet, source_row)
);

COMMENT ON TABLE retail.raw_transactions IS
  'UCI Online Retail II, both yearly sheets, loaded unchanged (one row per source row).';

-- Non-merchandise stock codes identified by profiling.
-- Codes are matched after upper-casing (see 02). Gift vouchers (stock codes
-- gift_0001_*, or descriptions containing
-- "gift voucher") and invoices prefixed 'A' are handled by rule in 02.
DROP TABLE IF EXISTS retail.non_merch_codes CASCADE;
CREATE TABLE retail.non_merch_codes (
    stock_code      varchar(20) PRIMARY KEY,
    non_merch_type  text        NOT NULL
);

INSERT INTO retail.non_merch_codes (stock_code, non_merch_type) VALUES
    ('POST',         'Postage and carriage'),
    ('DOT',          'Postage and carriage'),
    ('C2',           'Postage and carriage'),
    ('C3',           'Postage and carriage'),
    ('23444',        'Postage and carriage'),     -- 'Next Day Carriage'
    ('M',            'Manual adjustment'),      -- also 'm': codes are upper-cased in 02
    ('ADJUST',       'Manual adjustment'),
    ('ADJUST2',      'Manual adjustment'),
    ('D',            'Discount'),
    ('S',            'Samples'),
    ('BANK CHARGES', 'Bank charges'),
    ('AMAZONFEE',    'Marketplace fee'),
    ('CRUK',         'Charity commission'),
    ('B',            'Bad debt adjustment'),
    ('23702',        'Service (image licence)'),  -- 'High Resolution Image'
    ('GIFT',         'Gift voucher');
