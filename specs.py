"""25 hand-authored pilot specs for API Factory v2.

Each spec defines its API: resources, fields, validation, and business
rules. Written from catalog domain/capability concepts (see audit).
Copyright © 2026 Devin B. Royal. All Rights Reserved.
"""


def F(name, type, **kw):
    d = {"name": name, "type": type}
    d.update(kw)
    return d


def FK(name, resource):
    return F(name, "integer", required=True, references={"resource": resource})


SPECS = [
    {
        "slug": "loyalty-points-ledger", "name": "Loyalty Points Ledger API",
        "domain": "loyalty", "version": "1.0.0",
        "description": "Members earn and redeem loyalty points; the balance is the sum of ledger transactions and can never go negative.",
        "resources": [
            {"name": "member", "plural": "members", "fields": [
                F("email", "string", required=True, unique=True, format="email"),
                F("full_name", "string", required=True),
                F("tier", "string", enum=["bronze", "silver", "gold"], default="bronze"),
                F("points_balance", "integer", computed={"aggregate": "sum", "resource": "points_transactions", "fk": "member_id", "field": "points"}),
            ]},
            {"name": "points_transaction", "plural": "points_transactions", "fields": [
                FK("member_id", "members"),
                F("kind", "string", required=True, enum=["earn", "redeem", "adjust"]),
                F("points", "integer", required=True, min=-1000000, max=1000000),
                F("note", "string"),
            ], "rules": [
                {"type": "aggregate_floor", "fk": "member_id", "sum": "points", "floor": 0},
            ]},
        ],
    },
    {
        "slug": "cipher-key-registry", "name": "Cipher Key Registry API",
        "domain": "credentials", "version": "1.0.0",
        "description": "Registry of cryptographic keys with lifecycle status transitions and rotation events.",
        "resources": [
            {"name": "key_record", "plural": "key_records", "fields": [
                F("name", "string", required=True, unique=True),
                F("algorithm", "string", required=True, enum=["ed25519", "rsa-4096", "aes-256"]),
                F("status", "string", enum=["active", "suspended", "revoked"], default="active"),
                F("expires_on", "date"),
            ], "status_transitions": {"field": "status", "allowed": {
                "active": ["suspended", "revoked"], "suspended": ["active", "revoked"], "revoked": []}}},
            {"name": "rotation_event", "plural": "rotation_events", "fields": [
                FK("key_id", "key_records"),
                F("rotated_on", "date", required=True),
                F("reason", "string", required=True),
            ]},
        ],
    },
    {
        "slug": "subscription-billing", "name": "Subscription Billing API",
        "domain": "billing", "version": "1.0.0",
        "description": "Plans and customer subscriptions with lifecycle transitions and renewal-date ordering.",
        "resources": [
            {"name": "plan", "plural": "plans", "fields": [
                F("code", "string", required=True, unique=True),
                F("name", "string", required=True),
                F("price_cents", "integer", required=True, min=0),
                F("interval", "string", required=True, enum=["monthly", "yearly"]),
            ]},
            {"name": "subscription", "plural": "subscriptions", "fields": [
                FK("plan_id", "plans"),
                F("customer_email", "string", required=True, format="email"),
                F("status", "string", enum=["trialing", "active", "past_due", "cancelled"], default="trialing"),
                F("started_on", "date", required=True),
                F("renews_on", "date", required=True),
            ], "rules": [
                {"type": "field_compare", "field": "renews_on", "op": ">=", "other": "started_on"},
            ], "status_transitions": {"field": "status", "allowed": {
                "trialing": ["active", "cancelled"], "active": ["past_due", "cancelled"],
                "past_due": ["active", "cancelled"], "cancelled": []}}},
        ],
    },
    {
        "slug": "warehouse-inventory", "name": "Warehouse Inventory API",
        "domain": "inventory", "version": "1.0.0",
        "description": "Warehouses and their stock items with quantities and reorder levels.",
        "resources": [
            {"name": "warehouse", "plural": "warehouses", "fields": [
                F("code", "string", required=True, unique=True),
                F("name", "string", required=True),
                F("capacity", "integer", required=True, min=1),
            ]},
            {"name": "stock_item", "plural": "stock_items", "fields": [
                FK("warehouse_id", "warehouses"),
                F("sku", "string", required=True, unique=True),
                F("quantity", "integer", min=0, default=0),
                F("reorder_level", "integer", min=0, default=0),
            ]},
        ],
    },
    {
        "slug": "patient-encounters", "name": "Patient Encounters API",
        "domain": "healthcare", "version": "1.0.0",
        "description": "Patients and their clinical encounters.",
        "resources": [
            {"name": "patient", "plural": "patients", "fields": [
                F("mrn", "string", required=True, unique=True),
                F("full_name", "string", required=True),
                F("dob", "date", required=True),
            ]},
            {"name": "encounter", "plural": "encounters", "fields": [
                FK("patient_id", "patients"),
                F("kind", "string", required=True, enum=["visit", "lab", "imaging", "telehealth"]),
                F("occurred_on", "date", required=True),
                F("notes", "string"),
            ]},
        ],
    },
    {
        "slug": "insurance-claims", "name": "Insurance Claims API",
        "domain": "insurance", "version": "1.0.0",
        "description": "Policies and claims with a strict adjudication status flow.",
        "resources": [
            {"name": "policy", "plural": "policies", "fields": [
                F("policy_number", "string", required=True, unique=True),
                F("holder", "string", required=True),
                F("coverage_cents", "integer", required=True, min=0),
            ]},
            {"name": "claim", "plural": "claims", "fields": [
                FK("policy_id", "policies"),
                F("amount_cents", "integer", required=True, min=1),
                F("status", "string", enum=["filed", "under_review", "approved", "denied", "paid"], default="filed"),
                F("filed_on", "date", required=True),
            ], "status_transitions": {"field": "status", "allowed": {
                "filed": ["under_review", "denied"], "under_review": ["approved", "denied"],
                "approved": ["paid"], "denied": [], "paid": []}}},
        ],
    },
    {
        "slug": "course-catalog", "name": "Course Catalog API",
        "domain": "education", "version": "1.0.0",
        "description": "Courses and student enrollments.",
        "resources": [
            {"name": "course", "plural": "courses", "fields": [
                F("code", "string", required=True, unique=True),
                F("title", "string", required=True),
                F("credits", "integer", required=True, min=1, max=12),
            ]},
            {"name": "enrollment", "plural": "enrollments", "fields": [
                FK("course_id", "courses"),
                F("student_email", "string", required=True, format="email"),
                F("grade", "string", enum=["A", "B", "C", "D", "F"]),
                F("enrolled_on", "date", required=True),
            ]},
        ],
    },
    {
        "slug": "shipment-tracking", "name": "Shipment Tracking API",
        "domain": "logistics", "version": "1.0.0",
        "description": "Shipments with a delivery status flow.",
        "resources": [
            {"name": "shipment", "plural": "shipments", "fields": [
                F("tracking_code", "string", required=True, unique=True),
                F("origin", "string", required=True),
                F("destination", "string", required=True),
                F("status", "string", enum=["label_created", "in_transit", "out_for_delivery", "delivered", "returned"], default="label_created"),
                F("shipped_on", "date", required=True),
                F("delivered_on", "date"),
            ], "status_transitions": {"field": "status", "allowed": {
                "label_created": ["in_transit", "returned"], "in_transit": ["out_for_delivery", "returned"],
                "out_for_delivery": ["delivered", "returned"], "delivered": [], "returned": []}}},
        ],
    },
    {
        "slug": "media-transcoding", "name": "Media Transcoding API",
        "domain": "media", "version": "1.0.0",
        "description": "Media assets and transcoding jobs with a processing status flow.",
        "resources": [
            {"name": "media_asset", "plural": "media_assets", "fields": [
                F("title", "string", required=True),
                F("source_uri", "string", required=True),
                F("duration_seconds", "integer", required=True, min=1),
            ]},
            {"name": "transcode_job", "plural": "transcode_jobs", "fields": [
                FK("asset_id", "media_assets"),
                F("target_format", "string", required=True, enum=["mp4", "webm", "hls"]),
                F("status", "string", enum=["queued", "running", "completed", "failed"], default="queued"),
            ], "status_transitions": {"field": "status", "allowed": {
                "queued": ["running", "failed"], "running": ["completed", "failed"],
                "completed": [], "failed": ["queued"]}}},
        ],
    },
    {
        "slug": "sensor-telemetry", "name": "Sensor Telemetry API",
        "domain": "iot", "version": "1.0.0",
        "description": "Devices and their metric readings.",
        "resources": [
            {"name": "device", "plural": "devices", "fields": [
                F("serial", "string", required=True, unique=True),
                F("model", "string", required=True),
                F("location", "string"),
            ]},
            {"name": "reading", "plural": "readings", "fields": [
                FK("device_id", "devices"),
                F("metric", "string", required=True, enum=["temperature", "humidity", "pressure"]),
                F("value", "number", required=True),
                F("recorded_at", "datetime", required=True),
            ]},
        ],
    },
    {
        "slug": "contract-register", "name": "Contract Register API",
        "domain": "legal", "version": "1.0.0",
        "description": "Contracts with review/signing lifecycle and expiry ordering.",
        "resources": [
            {"name": "contract", "plural": "contracts", "fields": [
                F("reference", "string", required=True, unique=True),
                F("counterparty", "string", required=True),
                F("value_cents", "integer", required=True, min=0),
                F("status", "string", enum=["draft", "in_review", "signed", "terminated"], default="draft"),
                F("effective_on", "date", required=True),
                F("expires_on", "date", required=True),
            ], "rules": [
                {"type": "field_compare", "field": "expires_on", "op": ">=", "other": "effective_on"},
            ], "status_transitions": {"field": "status", "allowed": {
                "draft": ["in_review", "terminated"], "in_review": ["signed", "draft", "terminated"],
                "signed": ["terminated"], "terminated": []}}},
        ],
    },
    {
        "slug": "travel-reservations", "name": "Travel Reservations API",
        "domain": "travel", "version": "1.0.0",
        "description": "Properties and guest reservations; check-out must follow check-in.",
        "resources": [
            {"name": "property", "plural": "properties", "fields": [
                F("name", "string", required=True),
                F("city", "string", required=True),
                F("rooms", "integer", required=True, min=1),
            ]},
            {"name": "reservation", "plural": "reservations", "fields": [
                FK("property_id", "properties"),
                F("guest_email", "string", required=True, format="email"),
                F("check_in", "date", required=True),
                F("check_out", "date", required=True),
                F("status", "string", enum=["booked", "checked_in", "completed", "cancelled"], default="booked"),
            ], "rules": [
                {"type": "field_compare", "field": "check_out", "op": ">", "other": "check_in"},
            ], "status_transitions": {"field": "status", "allowed": {
                "booked": ["checked_in", "cancelled"], "checked_in": ["completed"],
                "completed": [], "cancelled": []}}},
        ],
    },
    {
        "slug": "payroll-runs", "name": "Payroll Runs API",
        "domain": "hr", "version": "1.0.0",
        "description": "Employees and payslips with period ordering.",
        "resources": [
            {"name": "employee", "plural": "employees", "fields": [
                F("employee_code", "string", required=True, unique=True),
                F("full_name", "string", required=True),
                F("salary_cents", "integer", required=True, min=0),
            ]},
            {"name": "payslip", "plural": "payslips", "fields": [
                FK("employee_id", "employees"),
                F("period_start", "date", required=True),
                F("period_end", "date", required=True),
                F("gross_cents", "integer", required=True, min=0),
            ], "rules": [
                {"type": "field_compare", "field": "period_end", "op": ">=", "other": "period_start"},
            ]},
        ],
    },
    {
        "slug": "security-incidents", "name": "Security Incidents API",
        "domain": "cybersecurity", "version": "1.0.0",
        "description": "Security incidents with a response lifecycle and analyst notes.",
        "resources": [
            {"name": "incident", "plural": "incidents", "fields": [
                F("reference", "string", required=True, unique=True),
                F("severity", "string", required=True, enum=["low", "medium", "high", "critical"]),
                F("status", "string", enum=["open", "investigating", "contained", "resolved"], default="open"),
                F("detected_at", "datetime", required=True),
            ], "status_transitions": {"field": "status", "allowed": {
                "open": ["investigating", "resolved"], "investigating": ["contained", "resolved"],
                "contained": ["resolved"], "resolved": []}}},
            {"name": "incident_note", "plural": "incident_notes", "fields": [
                FK("incident_id", "incidents"),
                F("author", "string", required=True),
                F("body", "string", required=True, min_length=3),
            ]},
        ],
    },
    {
        "slug": "carbon-ledger", "name": "Carbon Ledger API",
        "domain": "sustainability", "version": "1.0.0",
        "description": "Emission sources and recorded CO2 output.",
        "resources": [
            {"name": "emission_source", "plural": "emission_sources", "fields": [
                F("name", "string", required=True, unique=True),
                F("category", "string", required=True, enum=["energy", "travel", "waste", "supply_chain"]),
            ]},
            {"name": "emission_record", "plural": "emission_records", "fields": [
                FK("source_id", "emission_sources"),
                F("co2_kg", "number", required=True, min=0),
                F("recorded_on", "date", required=True),
            ]},
        ],
    },
    {
        "slug": "commerce-cart", "name": "Commerce Cart API",
        "domain": "commerce", "version": "1.0.0",
        "description": "Shopping carts whose total is the computed sum of their items.",
        "resources": [
            {"name": "cart", "plural": "carts", "fields": [
                F("session_code", "string", required=True, unique=True),
                F("status", "string", enum=["open", "checked_out", "abandoned"], default="open"),
                F("total_cents", "integer", computed={"aggregate": "sum", "resource": "cart_items", "fk": "cart_id", "field": "line_total_cents"}),
            ], "status_transitions": {"field": "status", "allowed": {
                "open": ["checked_out", "abandoned"], "checked_out": [], "abandoned": []}}},
            {"name": "cart_item", "plural": "cart_items", "fields": [
                FK("cart_id", "carts"),
                F("sku", "string", required=True),
                F("quantity", "integer", required=True, min=1),
                F("line_total_cents", "integer", required=True, min=0),
            ]},
        ],
    },
    {
        "slug": "accounts-reconciliation", "name": "Accounts Reconciliation API",
        "domain": "accounts", "version": "1.0.0",
        "description": "Ledger accounts whose balance is the computed sum of journal entries.",
        "resources": [
            {"name": "account", "plural": "accounts", "fields": [
                F("account_number", "string", required=True, unique=True),
                F("name", "string", required=True),
                F("currency", "string", required=True, pattern="^[A-Z]{3}$"),
                F("balance_cents", "integer", computed={"aggregate": "sum", "resource": "journal_entries", "fk": "account_id", "field": "amount_cents"}),
            ]},
            {"name": "journal_entry", "plural": "journal_entries", "fields": [
                FK("account_id", "accounts"),
                F("amount_cents", "integer", required=True, min=-100000000, max=100000000),
                F("memo", "string"),
                F("posted_on", "date", required=True),
            ]},
        ],
    },
    {
        "slug": "credential-verification", "name": "Credential Verification API",
        "domain": "credentials", "version": "1.0.0",
        "description": "Issued credentials and third-party verification checks.",
        "resources": [
            {"name": "credential", "plural": "credentials", "fields": [
                F("credential_id", "string", required=True, unique=True),
                F("holder", "string", required=True),
                F("kind", "string", required=True, enum=["license", "certification", "degree"]),
                F("issued_on", "date", required=True),
                F("expires_on", "date", required=True),
            ], "rules": [
                {"type": "field_compare", "field": "expires_on", "op": ">", "other": "issued_on"},
            ]},
            {"name": "verification", "plural": "verifications", "fields": [
                FK("credential_id", "credentials"),
                F("verifier", "string", required=True),
                F("result", "string", required=True, enum=["valid", "invalid", "expired"]),
                F("checked_at", "datetime", required=True),
            ]},
        ],
    },
    {
        "slug": "realestate-listings", "name": "Real Estate Listings API",
        "domain": "realestate", "version": "1.0.0",
        "description": "Property listings with a sales lifecycle and scheduled showings.",
        "resources": [
            {"name": "listing", "plural": "listings", "fields": [
                F("mls_number", "string", required=True, unique=True),
                F("address", "string", required=True),
                F("price_cents", "integer", required=True, min=1),
                F("status", "string", enum=["active", "pending", "sold", "withdrawn"], default="active"),
            ], "status_transitions": {"field": "status", "allowed": {
                "active": ["pending", "withdrawn"], "pending": ["sold", "active", "withdrawn"],
                "sold": [], "withdrawn": []}}},
            {"name": "showing", "plural": "showings", "fields": [
                FK("listing_id", "listings"),
                F("agent", "string", required=True),
                F("scheduled_at", "datetime", required=True),
            ]},
        ],
    },
    {
        "slug": "licensing-permits", "name": "Licensing Permits API",
        "domain": "licensing", "version": "1.0.0",
        "description": "Permits with a review lifecycle and inspection records.",
        "resources": [
            {"name": "permit", "plural": "permits", "fields": [
                F("permit_number", "string", required=True, unique=True),
                F("applicant", "string", required=True),
                F("kind", "string", required=True, enum=["building", "food", "signage", "event"]),
                F("status", "string", enum=["applied", "under_review", "approved", "denied", "expired"], default="applied"),
            ], "status_transitions": {"field": "status", "allowed": {
                "applied": ["under_review", "denied"], "under_review": ["approved", "denied"],
                "approved": ["expired"], "denied": [], "expired": []}}},
            {"name": "inspection", "plural": "inspections", "fields": [
                FK("permit_id", "permits"),
                F("inspector", "string", required=True),
                F("passed", "boolean", required=True),
                F("inspected_on", "date", required=True),
            ]},
        ],
    },
    {
        "slug": "webhook-subscriptions", "name": "Webhook Subscriptions API",
        "domain": "webhooks", "version": "1.0.0",
        "description": "Webhook endpoints and their delivery attempts.",
        "resources": [
            {"name": "endpoint", "plural": "endpoints", "fields": [
                F("url", "string", required=True, pattern="^https://"),
                F("secret_hint", "string"),
                F("active", "boolean", default=True),
            ]},
            {"name": "delivery", "plural": "deliveries", "fields": [
                FK("endpoint_id", "endpoints"),
                F("event_type", "string", required=True),
                F("status_code", "integer", required=True, min=100, max=599),
                F("delivered_at", "datetime", required=True),
            ]},
        ],
    },
    {
        "slug": "fleet-vehicles", "name": "Fleet Vehicles API",
        "domain": "logistics", "version": "1.0.0",
        "description": "Vehicles and their maintenance history.",
        "resources": [
            {"name": "vehicle", "plural": "vehicles", "fields": [
                F("vin", "string", required=True, unique=True),
                F("make", "string", required=True),
                F("odometer_km", "integer", min=0, default=0),
            ]},
            {"name": "maintenance_record", "plural": "maintenance_records", "fields": [
                FK("vehicle_id", "vehicles"),
                F("service_kind", "string", required=True, enum=["oil", "tires", "brakes", "inspection"]),
                F("odometer_km", "integer", required=True, min=0),
                F("serviced_on", "date", required=True),
            ]},
        ],
    },
    {
        "slug": "library-catalog", "name": "Library Catalog API",
        "domain": "education", "version": "1.0.0",
        "description": "Books and loans; a loan's due date must not precede its loan date.",
        "resources": [
            {"name": "book", "plural": "books", "fields": [
                F("isbn", "string", required=True, unique=True),
                F("title", "string", required=True),
                F("author", "string", required=True),
            ]},
            {"name": "loan", "plural": "loans", "fields": [
                FK("book_id", "books"),
                F("borrower_email", "string", required=True, format="email"),
                F("loaned_on", "date", required=True),
                F("due_on", "date", required=True),
                F("returned_on", "date"),
            ], "rules": [
                {"type": "field_compare", "field": "due_on", "op": ">=", "other": "loaned_on"},
            ]},
        ],
    },
    {
        "slug": "appointment-scheduling", "name": "Appointment Scheduling API",
        "domain": "healthcare", "version": "1.0.0",
        "description": "Providers and appointments; an appointment must end after it starts.",
        "resources": [
            {"name": "provider", "plural": "providers", "fields": [
                F("name", "string", required=True),
                F("specialty", "string", required=True),
            ]},
            {"name": "appointment", "plural": "appointments", "fields": [
                FK("provider_id", "providers"),
                F("patient_email", "string", required=True, format="email"),
                F("starts_at", "datetime", required=True),
                F("ends_at", "datetime", required=True),
                F("status", "string", enum=["scheduled", "completed", "no_show", "cancelled"], default="scheduled"),
            ], "rules": [
                {"type": "field_compare", "field": "ends_at", "op": ">", "other": "starts_at"},
            ], "status_transitions": {"field": "status", "allowed": {
                "scheduled": ["completed", "no_show", "cancelled"], "completed": [],
                "no_show": [], "cancelled": []}}},
        ],
    },
    {
        "slug": "invoice-issuing", "name": "Invoice Issuing API",
        "domain": "invoicing", "version": "1.0.0",
        "description": "Invoices whose total is the computed sum of their lines, with a payment lifecycle.",
        "resources": [
            {"name": "invoice", "plural": "invoices", "fields": [
                F("invoice_number", "string", required=True, unique=True),
                F("customer", "string", required=True),
                F("status", "string", enum=["draft", "sent", "paid", "void"], default="draft"),
                F("issued_on", "date", required=True),
                F("total_cents", "integer", computed={"aggregate": "sum", "resource": "invoice_lines", "fk": "invoice_id", "field": "amount_cents"}),
            ], "status_transitions": {"field": "status", "allowed": {
                "draft": ["sent", "void"], "sent": ["paid", "void"], "paid": [], "void": []}}},
            {"name": "invoice_line", "plural": "invoice_lines", "fields": [
                FK("invoice_id", "invoices"),
                F("description", "string", required=True),
                F("amount_cents", "integer", required=True, min=0),
            ]},
        ],
    },
]
