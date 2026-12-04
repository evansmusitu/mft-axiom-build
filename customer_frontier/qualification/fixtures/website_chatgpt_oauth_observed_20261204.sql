-- Read-only observed production OAuth DDL on 2026-12-04. Schema only, no rows.
CREATE TABLE oauth_access_tokens (token_hash TEXT PRIMARY KEY, api_key_id TEXT NOT NULL, client_id TEXT NOT NULL, customer_id TEXT NOT NULL, issuer TEXT NOT NULL, resource TEXT NOT NULL, scope TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL, revoked_at TEXT);
CREATE TABLE oauth_authorization_codes (code_hash TEXT PRIMARY KEY, client_id TEXT NOT NULL, customer_id TEXT NOT NULL, redirect_uri TEXT NOT NULL, resource TEXT NOT NULL, scope TEXT NOT NULL, code_challenge TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL, used_at TEXT);
CREATE TABLE oauth_authorization_flows (id TEXT PRIMARY KEY, client_id TEXT NOT NULL, redirect_uri TEXT NOT NULL, state TEXT NOT NULL, resource TEXT NOT NULL, scope TEXT NOT NULL, code_challenge TEXT NOT NULL, nonce_hash TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL, used_at TEXT);
CREATE TABLE oauth_clients (client_id TEXT PRIMARY KEY, redirect_uris_json TEXT NOT NULL, client_name TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE oauth_identity_claims (customer_id TEXT PRIMARY KEY, email_verified_at TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE oauth_oidc_code_nonces (code_hash TEXT PRIMARY KEY,nonce TEXT NOT NULL,created_at TEXT NOT NULL,expires_at TEXT NOT NULL);
CREATE TABLE oauth_oidc_flow_nonces (flow_id TEXT PRIMARY KEY,nonce TEXT NOT NULL,created_at TEXT NOT NULL,expires_at TEXT NOT NULL);
CREATE TABLE oauth_oidc_signing_keys (kid TEXT PRIMARY KEY,private_jwk_json TEXT NOT NULL,public_jwk_json TEXT NOT NULL,alg TEXT NOT NULL,created_at TEXT NOT NULL,retired_at TEXT);
CREATE TABLE oauth_refresh_tokens (token_hash TEXT PRIMARY KEY, api_key_id TEXT NOT NULL, client_id TEXT NOT NULL, customer_id TEXT NOT NULL, resource TEXT NOT NULL, scope TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL, revoked_at TEXT);
