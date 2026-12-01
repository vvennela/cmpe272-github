-- A null limit preserves the physical shuttle capacity for existing routes.
ALTER TABLE shuttle_routes
    ADD COLUMN IF NOT EXISTS seat_limit INTEGER CHECK (seat_limit > 0);
