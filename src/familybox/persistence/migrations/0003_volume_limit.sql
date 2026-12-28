CREATE TABLE volume_limits (
    device_id TEXT PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE,
    maximum INTEGER NOT NULL CHECK (maximum BETWEEN 1 AND 100),
    pin_salt BLOB NOT NULL,
    pin_hash BLOB NOT NULL
);
