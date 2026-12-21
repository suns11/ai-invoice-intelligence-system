# Database schema

```mermaid
erDiagram
  documents ||--o{ invoices : has
  documents ||--o{ validation_issues : has
  documents ||--o{ processing_events : logs
  documents ||--o{ jobs : queued_as
  documents ||--o{ embeddings : indexed_as
  invoices  ||--o{ validation_issues : flagged_by
  invoices  ||--o{ corrections : edited_by
  invoices  ||--o{ reconciliations : compared_in

  documents { string id PK
    string filename
    string file_type "pdf|image|spreadsheet"
    string sha256
    int page_count
    string status "queued|processing|completed|needs_review|failed"
    string stage
    int progress
    text error
    bool needs_review
    float ocr_confidence
    string extraction_mode
    text extracted_text
    datetime created_at
    int processing_ms }
  invoices { int id PK
    string document_id FK
    int seq
    int page_start
    int page_end
    string source "rules|llm|table|rules_fallback"
    string invoice_number
    string invoice_date
    string supplier_name
    string customer_name
    string currency
    float subtotal
    float tax
    float total
    json line_items
    json field_confidence
    json missing_fields
    string invoice_key "normalised, indexed"
    string supplier_key
    bool needs_review
    string review_status "pending|corrected|approved" }
  validation_issues { int id PK
    string document_id FK
    int invoice_id FK
    int related_invoice_id
    string code
    string severity "error|warning|info"
    string field
    text message
    json details }
  processing_events { int id PK
    string document_id FK
    string stage
    string status
    text message
    int duration_ms
    datetime created_at }
  jobs { int id PK
    string document_id FK
    string status
    int attempts
    text error }
  embeddings { int id PK
    string document_id FK
    int chunk_index
    string kind "text|summary"
    text text
    string provider "local|gemini"
    json vector }
  corrections { int id PK
    int invoice_id FK
    string field
    text old_value
    text new_value
    datetime created_at }
  reconciliations { int id PK
    int invoice_a_id
    int invoice_b_id
    string kind "pdf-pdf|pdf-excel"
    string status "match|mismatch"
    json differences }
```

**Indexes:** `documents(status, needs_review, sha256, created_at)`, `invoices(document_id, invoice_number, supplier_name, invoice_date, total, invoice_key, needs_review)`, `validation_issues(document_id, invoice_id, code)`, `embeddings(document_id, provider)`.

**Processing history** = `processing_events` (per stage, with duration) + `jobs` (attempts) + `corrections` (audit trail of manual edits).

**Validation issue codes:** `MISSING_FIELD`, `MISSING_LINE_ITEMS`, `INVALID_NUMBER`, `NEGATIVE_AMOUNT`, `ZERO_TOTAL`, `INVALID_DATE`, `FUTURE_DATE`, `DUE_BEFORE_INVOICE`, `UNKNOWN_CURRENCY`, `LINE_ITEM_MATH`, `LINES_SUBTOTAL_MISMATCH`, `LINES_TOTAL_MISMATCH`, `TOTAL_MISMATCH`, `TAX_NOT_FOUND`, `TAX_TOO_HIGH`, `LOW_CONFIDENCE`, `DUPLICATE_INVOICE`, `CROSS_MISMATCH`, `NO_INVOICE_DETECTED`.
