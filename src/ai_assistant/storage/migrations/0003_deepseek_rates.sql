CREATE TABLE provider_rates_new (
    id TEXT PRIMARY KEY,
    provider TEXT NOT NULL CHECK (provider IN ('openai','gemini','deepseek')),
    model TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    tier TEXT NOT NULL CHECK (tier = 'standard'),
    modality TEXT NOT NULL CHECK (modality = 'text'),
    tariff TEXT NOT NULL,
    source TEXT NOT NULL,
    effective_from TEXT NOT NULL,
    effective_until TEXT NOT NULL CHECK (effective_until > effective_from),
    verified_at TEXT NOT NULL CHECK (verified_at < effective_until)
) STRICT;
INSERT INTO provider_rates_new SELECT * FROM provider_rates;
DROP TABLE provider_rates;
ALTER TABLE provider_rates_new RENAME TO provider_rates;
CREATE INDEX rate_profile_dates ON provider_rates(provider, model, endpoint, effective_from);
