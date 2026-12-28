-- Preserve the most recent bookmark on upgrade when its card is unambiguous.
CREATE TABLE last_card (
    device_id TEXT PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE,
    uid TEXT NOT NULL,
    content_id TEXT NOT NULL REFERENCES content(id) ON DELETE CASCADE
);

INSERT INTO last_card (device_id, uid, content_id)
SELECT p.device_id, MIN(t.uid), p.content_id
FROM playback_state AS p JOIN tags AS t ON t.content_id = p.content_id
WHERE p.content_id = (
    SELECT content_id FROM playback_state WHERE device_id = p.device_id
    ORDER BY updated_at DESC, content_id LIMIT 1
)
GROUP BY p.device_id, p.content_id
HAVING COUNT(*) = 1;
