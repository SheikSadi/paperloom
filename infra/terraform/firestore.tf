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
resource "google_firestore_index" "chunk_embedding" {
  project     = var.project_id
  database    = google_firestore_database.paperloom.name
  collection  = "chunks"
  query_scope = "COLLECTION_GROUP"

  fields {
    field_path = "embedding"
    vector_config {
      dimension = var.firestore_vector_dimension
      flat {}
    }
  }

  depends_on = [google_firestore_database.paperloom]
}
