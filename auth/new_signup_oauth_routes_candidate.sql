-- NOT_RELEASE. Additive route marker in the OAuth account D1. It prevents a
-- website flow being downgraded through the retained account-key handler.
CREATE TABLE oauth_signup_flow_routes_v1 (
 flow_id TEXT PRIMARY KEY NOT NULL REFERENCES oauth_authorization_flows(id),
 created_at TEXT NOT NULL
);
CREATE TRIGGER oauth_signup_flow_route_replace BEFORE INSERT ON oauth_signup_flow_routes_v1
WHEN EXISTS(SELECT 1 FROM oauth_signup_flow_routes_v1 WHERE flow_id=NEW.flow_id)
BEGIN SELECT RAISE(ABORT,'signup_flow_route_replace_denied'); END;
CREATE TRIGGER oauth_signup_flow_route_immutable BEFORE UPDATE ON oauth_signup_flow_routes_v1
BEGIN SELECT RAISE(ABORT,'signup_flow_route_immutable'); END;
CREATE TRIGGER oauth_signup_flow_route_nodelete BEFORE DELETE ON oauth_signup_flow_routes_v1
BEGIN SELECT RAISE(ABORT,'signup_flow_route_nodelete'); END;
