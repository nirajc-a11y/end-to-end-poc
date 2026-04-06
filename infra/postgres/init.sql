CREATE EXTENSION IF NOT EXISTS "pgcrypto";

CREATE TABLE IF NOT EXISTS tenants (
  id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  name       TEXT NOT NULL,
  created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS agents (
  id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id  UUID NOT NULL REFERENCES tenants(id),
  name       TEXT NOT NULL,
  email      TEXT UNIQUE NOT NULL,
  created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS phone_numbers (
  number    TEXT PRIMARY KEY,
  tenant_id UUID NOT NULL REFERENCES tenants(id)
);

CREATE TABLE IF NOT EXISTS tenant_ai_config (
  tenant_id     UUID PRIMARY KEY REFERENCES tenants(id),
  system_prompt TEXT NOT NULL,
  voice         TEXT DEFAULT 'aura-asteria-en',
  llm_model     TEXT DEFAULT 'meta-llama/llama-4-scout-17b-16e-instruct',
  max_tokens    INTEGER DEFAULT 256
);

CREATE TABLE IF NOT EXISTS calls (
  id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  call_id      TEXT UNIQUE NOT NULL,
  tenant_id    UUID NOT NULL REFERENCES tenants(id),
  phone_from   TEXT NOT NULL,
  phone_to     TEXT NOT NULL,
  status       TEXT NOT NULL DEFAULT 'initiated',
  livekit_room TEXT,
  agent_id     UUID REFERENCES agents(id),
  created_at   TIMESTAMPTZ DEFAULT now(),
  updated_at   TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX ON calls (tenant_id);
CREATE INDEX ON calls (status);

-- Seed: default tenant + phone number for local dev
INSERT INTO tenants (id, name) VALUES
  ('00000000-0000-0000-0000-000000000001', 'default')
ON CONFLICT DO NOTHING;

-- TODO: Replace +10000000000 with your actual Plivo number before testing
INSERT INTO phone_numbers (number, tenant_id) VALUES
  ('+10000000000', '00000000-0000-0000-0000-000000000001')
ON CONFLICT DO NOTHING;
