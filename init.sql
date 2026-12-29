\set ON_ERROR_STOP on
\getenv api_key API_PASSWORD
\getenv worker_key WORKER_PASSWORD
\getenv scaler_key SCALER_PASSWORD
BEGIN;
CREATE ROLE parcel_api LOGIN PASSWORD :'api_key';
CREATE ROLE parcel_worker LOGIN PASSWORD :'worker_key';
CREATE ROLE parcel_scaler LOGIN PASSWORD :'scaler_key';

CREATE TABLE batches (
  id text PRIMARY KEY,
  quantity int NOT NULL CHECK (quantity BETWEEN 1 AND 300)
);
CREATE TABLE jobs (
  batch text NOT NULL REFERENCES batches(id),
  item int NOT NULL,
  completed_at timestamptz,
  processor text,
  PRIMARY KEY (batch, item),
  CHECK ((completed_at IS NULL) = (processor IS NULL))
);
CREATE INDEX waiting ON jobs(batch, item) WHERE completed_at IS NULL;
CREATE VIEW pending_count AS SELECT count(*) AS depth FROM jobs WHERE completed_at IS NULL;

GRANT INSERT, SELECT ON batches TO parcel_api;
GRANT INSERT (batch, item), SELECT ON jobs TO parcel_api;
GRANT SELECT, UPDATE (completed_at, processor) ON jobs TO parcel_worker;
GRANT SELECT ON pending_count TO parcel_scaler;
COMMIT;
