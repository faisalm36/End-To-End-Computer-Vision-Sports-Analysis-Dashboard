-- Migration 011: PlayerFocus / Always-on Spotlight options + highlight clip playlist.
-- Adds player_tracks.options (JSON text) and player_highlights table.
-- Idempotent. Fresh installs also get these via schema.sql / SQLAlchemy models.

USE soccer_analytics_app;

-- Spotlight toggles on the track job
SET @col_exists = (
  SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'player_tracks' AND COLUMN_NAME = 'options'
);
SET @sql = IF(@col_exists = 0,
  'ALTER TABLE player_tracks ADD COLUMN options TEXT NULL AFTER stats',
  'SELECT 1');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @vid_type = (SELECT COLUMN_TYPE FROM information_schema.COLUMNS
                 WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'match_videos' AND COLUMN_NAME = 'video_id');
SET @uid_type = (SELECT COLUMN_TYPE FROM information_schema.COLUMNS
                 WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'users' AND COLUMN_NAME = 'user_id');
SET @tid_type = (SELECT COLUMN_TYPE FROM information_schema.COLUMNS
                 WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'player_tracks' AND COLUMN_NAME = 'track_id');

SET @sql = CONCAT('CREATE TABLE IF NOT EXISTS player_highlights (
  highlight_id   INT          NOT NULL AUTO_INCREMENT,
  track_id       ', @tid_type, '          NOT NULL,
  video_id       ', @vid_type, '          NOT NULL,
  user_id        ', @uid_type, '          NOT NULL,
  title          VARCHAR(120) NULL,
  kind           VARCHAR(32)  NOT NULL DEFAULT ''manual'',
  start_t        FLOAT        NOT NULL,
  end_t          FLOAT        NOT NULL,
  file_path      VARCHAR(500) NULL,
  created_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (highlight_id),
  KEY ix_player_highlights_track_id (track_id),
  KEY ix_player_highlights_video_id (video_id),
  KEY ix_player_highlights_user_id (user_id),
  CONSTRAINT fk_ph_track FOREIGN KEY (track_id) REFERENCES player_tracks (track_id) ON DELETE CASCADE,
  CONSTRAINT fk_ph_video FOREIGN KEY (video_id) REFERENCES match_videos (video_id) ON DELETE CASCADE,
  CONSTRAINT fk_ph_user FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci');
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SELECT 'migration 011_spotlight_highlights applied' AS status;
