import { defineConfig } from "@neon/config/v1";

/**
 * Sophia production Neon resources.
 * Postgres is provided by the linked Neon project; this declares private
 * object storage for call recordings. Run `neon deploy` after linking.
 */
export default defineConfig({
  buckets: {
    "sophia-recordings": {},
  },
});
