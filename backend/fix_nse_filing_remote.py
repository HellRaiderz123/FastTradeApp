import psycopg2

REMOTE = dict(host="0.tcp.in.ngrok.io", port=25783, dbname="fasttrade",
              user="fasttrade", password="your_new_password", connect_timeout=10)
LOCAL  = dict(host="localhost", port=5432, dbname="fasttrade",
              user="fasttrade", password="your_new_password", connect_timeout=10)

# Expected columns from SQLAlchemy model
EXPECTED = {
    "id":               "integer",
    "symbol":           "character varying",
    "company":          "character varying",
    "headline":         "character varying",
    "category":         "character varying",
    "impact":           "character varying",
    "pdf_url":          "character varying",
    "published_at":     "character varying",
    "pdf_text":         "text",
    "pdf_extracted":    "boolean",
    "sentiment":        "character varying",
    "sentiment_score":  "double precision",
    "summary":          "text",
    "key_numbers":      "text",
    "signal_tags":      "text",
    "passed_filter":    "boolean",
    "avg_volume":       "double precision",
    "filter_reason":    "character varying",
    "analysed_at":      "timestamp with time zone",
    "dedup_key":        "character varying",
}

ADD_COL_SQL = {
    "company":          "ALTER TABLE nse_filing_analysis ADD COLUMN IF NOT EXISTS company VARCHAR",
    "headline":         "ALTER TABLE nse_filing_analysis ADD COLUMN IF NOT EXISTS headline VARCHAR",
    "category":         "ALTER TABLE nse_filing_analysis ADD COLUMN IF NOT EXISTS category VARCHAR",
    "impact":           "ALTER TABLE nse_filing_analysis ADD COLUMN IF NOT EXISTS impact VARCHAR",
    "pdf_url":          "ALTER TABLE nse_filing_analysis ADD COLUMN IF NOT EXISTS pdf_url VARCHAR",
    "published_at":     "ALTER TABLE nse_filing_analysis ADD COLUMN IF NOT EXISTS published_at VARCHAR",
    "pdf_text":         "ALTER TABLE nse_filing_analysis ADD COLUMN IF NOT EXISTS pdf_text TEXT",
    "pdf_extracted":    "ALTER TABLE nse_filing_analysis ADD COLUMN IF NOT EXISTS pdf_extracted BOOLEAN DEFAULT FALSE",
    "sentiment_score":  "ALTER TABLE nse_filing_analysis ADD COLUMN IF NOT EXISTS sentiment_score DOUBLE PRECISION",
    "key_numbers":      "ALTER TABLE nse_filing_analysis ADD COLUMN IF NOT EXISTS key_numbers TEXT",
    "signal_tags":      "ALTER TABLE nse_filing_analysis ADD COLUMN IF NOT EXISTS signal_tags TEXT",
    "passed_filter":    "ALTER TABLE nse_filing_analysis ADD COLUMN IF NOT EXISTS passed_filter BOOLEAN DEFAULT FALSE",
    "avg_volume":       "ALTER TABLE nse_filing_analysis ADD COLUMN IF NOT EXISTS avg_volume DOUBLE PRECISION",
    "filter_reason":    "ALTER TABLE nse_filing_analysis ADD COLUMN IF NOT EXISTS filter_reason VARCHAR",
    "analysed_at":      "ALTER TABLE nse_filing_analysis ADD COLUMN IF NOT EXISTS analysed_at TIMESTAMPTZ DEFAULT NOW()",
    "dedup_key":        "ALTER TABLE nse_filing_analysis ADD COLUMN IF NOT EXISTS dedup_key VARCHAR",
    "sentiment":        "ALTER TABLE nse_filing_analysis ADD COLUMN IF NOT EXISTS sentiment VARCHAR",
    "summary":          "ALTER TABLE nse_filing_analysis ADD COLUMN IF NOT EXISTS summary TEXT",
}

print("Connecting to remote (port 25783)...")
rconn = psycopg2.connect(**REMOTE)
rcur  = rconn.cursor()
print("Remote: OK")

# Get current columns
rcur.execute("""
    SELECT column_name, data_type FROM information_schema.columns
    WHERE table_name='nse_filing_analysis' ORDER BY ordinal_position
""")
existing = {r[0]: r[1] for r in rcur.fetchall()}

rcur.execute("SELECT COUNT(*) FROM nse_filing_analysis")
count = rcur.fetchone()[0]

print(f"\nCurrent columns on remote ({len(existing)}, {count} rows):")
for col, dtype in existing.items():
    status = "OK" if col in EXPECTED else "EXTRA"
    print(f"  {status:<6} {col:<25} {dtype}")

missing_cols = [c for c in EXPECTED if c not in existing]
print(f"\nMissing columns ({len(missing_cols)}): {missing_cols}")

if missing_cols:
    print("\nAdding missing columns...")
    for col in missing_cols:
        sql = ADD_COL_SQL.get(col)
        if not sql:
            print(f"  SKIP  {col} (no DDL defined)")
            continue
        try:
            rcur.execute(sql)
            rconn.commit()
            print(f"  OK    {col}")
        except Exception as e:
            rconn.rollback()
            print(f"  ERR   {col}: {e}")

    # Add unique constraint on dedup_key if missing
    if "dedup_key" in missing_cols:
        try:
            rcur.execute("ALTER TABLE nse_filing_analysis ADD CONSTRAINT uq_nse_filing_dedup UNIQUE (dedup_key)")
            rconn.commit()
            print("  OK    unique constraint on dedup_key")
        except Exception as e:
            rconn.rollback()
            print(f"  SKIP  dedup_key unique: {e}")

    # Add indexes
    for idx_sql in [
        "CREATE INDEX IF NOT EXISTS ix_filing_analysis_symbol ON nse_filing_analysis(symbol)",
        "CREATE INDEX IF NOT EXISTS ix_filing_analysis_sentiment ON nse_filing_analysis(sentiment)",
        "CREATE INDEX IF NOT EXISTS ix_filing_analysis_analysed_at ON nse_filing_analysis(analysed_at)",
    ]:
        try:
            rcur.execute(idx_sql)
            rconn.commit()
        except Exception:
            rconn.rollback()

print("\nMigrating data from local...")
lconn = psycopg2.connect(**LOCAL)
lcur  = lconn.cursor()
lcur.execute("SELECT COUNT(*) FROM nse_filing_analysis")
local_count = lcur.fetchone()[0]
print(f"Local rows: {local_count}")

if local_count > 0:
    lcur.execute("SELECT id,symbol,company,headline,category,impact,pdf_url,published_at,pdf_text,pdf_extracted,sentiment,sentiment_score,summary,key_numbers,signal_tags,passed_filter,avg_volume,filter_reason,analysed_at,dedup_key FROM nse_filing_analysis")
    rows = lcur.fetchall()

    rcur.execute("TRUNCATE TABLE nse_filing_analysis RESTART IDENTITY CASCADE")
    rconn.commit()

    insert_sql = """
        INSERT INTO nse_filing_analysis
        (id,symbol,company,headline,category,impact,pdf_url,published_at,pdf_text,pdf_extracted,
         sentiment,sentiment_score,summary,key_numbers,signal_tags,passed_filter,avg_volume,
         filter_reason,analysed_at,dedup_key)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (dedup_key) DO NOTHING
    """
    ok = 0
    BATCH = 100
    for i in range(0, len(rows), BATCH):
        batch = rows[i:i+BATCH]
        try:
            rcur.executemany(insert_sql, batch)
            rconn.commit()
            ok += len(batch)
            print(f"  {ok}/{local_count} rows...", end="\r", flush=True)
        except Exception as e:
            rconn.rollback()
            print(f"\n  ERR batch {i}: {e}")

    # reset sequence
    rcur.execute("SELECT setval(pg_get_serial_sequence('nse_filing_analysis','id'), COALESCE((SELECT MAX(id) FROM nse_filing_analysis),1))")
    rconn.commit()
    print(f"\n  Done: {ok} rows inserted")

rconn.close()
lconn.close()
print("\nAll done.")
