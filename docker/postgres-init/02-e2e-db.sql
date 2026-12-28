-- Separate database for the end-to-end tests (dev only). `e2e/server/run_api.py` also creates
-- it when missing, e.g. on a volume made before this script existed.
CREATE DATABASE fireplan_e2e OWNER fireplan;
