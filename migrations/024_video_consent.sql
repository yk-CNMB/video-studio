ALTER TABLE generation_routes ADD COLUMN video_consent INTEGER NOT NULL DEFAULT 0 CHECK(video_consent IN (0,1));
CREATE TRIGGER revoke_video_consent AFTER UPDATE OF base_url,model_name,api_key_ref ON api_providers
WHEN NEW.stage='video' AND (OLD.base_url IS NOT NEW.base_url OR OLD.model_name IS NOT NEW.model_name OR OLD.api_key_ref IS NOT NEW.api_key_ref)
BEGIN
 UPDATE generation_routes SET video_consent=0 WHERE provider_id=NEW.id;
END;
PRAGMA user_version=24;
