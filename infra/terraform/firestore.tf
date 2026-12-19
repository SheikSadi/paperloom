resource "google_firestore_database" "paperloom" {
  project     = var.project_id
  name        = "(default)"
  location_id = var.region
  type        = "FIRESTORE_NATIVE"

  depends_on = [time_sleep.after_apis]

  lifecycle {
    prevent_destroy = true
  }
}

# Collection-group index so find_nearest can run on papers/{paper_id}/chunks.
# Vector indexes require __name__ before the vector field. Firestore stores that
# order, and the Google provider only suppresses a trailing __name__, so omitting
# it here forces a replace on every later plan (then Error 409 while the old
# index is still deleting). Declare the field in the order Firestore returns it.
resource "google_firestore_index" "chunk_embedding" {
  project     = var.project_id
  database    = google_firestore_database.paperloom.name
  collection  = "chunks"
  query_scope = "COLLECTION_GROUP"

  fields {
    field_path = "__name__"
    order      = "ASCENDING"
  }

  fields {
    field_path = "embedding"
    vector_config {
      dimension = var.firestore_vector_dimension
      flat {}
    }
  }

  depends_on = [google_firestore_database.paperloom]
}
