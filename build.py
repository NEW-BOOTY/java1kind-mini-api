#!/usr/bin/env python3
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
import os, shutil, html, json, re

ROOT = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(ROOT, "site")
YEAR = 2026
CONTACT_EMAIL = "Java1kind@programmer.net"  # single config point — change in assets/main.js after build if needed

PRODUCTS = [
 # slug, name, tier, individual, team, enterprise, description, audience
 ("clinical-trial-registry-api","Clinical Trial Registry API",1,195,1298.05,4875,
  "Manages clinical trials with protocol versioning, participant enrollment caps, state machine lifecycle (planning \u2192 active \u2192 completed), and adverse event recording.",
  "Life sciences companies, CROs, and hospital research departments."),
 ("e-commerce-orders-api","E-Commerce Orders API",1,195,1298.05,4875,
  "Full order lifecycle with line items, tax and discount calculations, payment recording, and state machine (pending \u2192 confirmed \u2192 shipped \u2192 delivered).",
  "E-commerce platforms and marketplaces."),
 ("multi-warehouse-inventory-allocation-api","Multi-Warehouse Inventory Allocation API",1,195,1298.05,4875,
  "Priority-ordered inventory allocation across multiple warehouse locations. Prevents overselling through transactional reservation. Supports partial fulfillment, idempotency, and expiry-based automatic release.",
  "Multi-location retailers and third-party logistics providers."),
 ("subscription-proration-billing-api","Subscription Proration Billing API",1,195,1298.05,4875,
  "Calculates upgrade, downgrade, and cancellation proration with daily-rate precision, Decimal arithmetic, and idempotent invoice generation.",
  "SaaS billing teams handling mid-cycle plan changes."),
 ("contract-management-api","Contract Management API",2,195,973.05,3250,
  "Full contract lifecycle (draft \u2192 active \u2192 expired \u2192 terminated), amendment tracking, obligation management, and document submission.",
  "Legal, procurement, and vendor management teams."),
 ("fleet-telematics-api","Fleet Telematics API",2,195,973.05,3250,
  "Vehicle registration, telemetry event recording, driver assignment, geofence compliance, and maintenance scheduling.",
  "Fleet operators and logistics companies."),
 ("hr-leave-management-api","HR Leave Management API",2,195,973.05,3250,
  "Leave requests, manager approval workflow, balance tracking across leave types, and balance enforcement preventing negative leave.",
  "HR departments and SMBs."),
 ("inventory-management-api","Inventory Management API",2,195,973.05,3250,
  "Stock receipt, reservation with oversell prevention, adjustment, movement history, and reorder threshold alerts.",
  "Retailers, warehouses, and supply chain teams."),
 ("invoice-management-api","Invoice Management API",2,195,973.05,3250,
  "Line-item invoices with Decimal subtotals, tax, discounts, payment recording, and immutability on paid invoices.",
  "Freelancers, agencies, and B2B billing teams."),
 ("property-lease-management-api","Property Lease Management API",2,195,973.05,3250,
  "Lease lifecycle, rent payment recording with balance tracking, maintenance requests, and lease renewal.",
  "Property managers and real estate companies."),
 ("saas-entitlement-api","SaaS Entitlement API",2,195,973.05,3250,
  "Subscription plan management, quota enforcement, usage recording with idempotency, monthly reset, and overage detection.",
  "SaaS developers needing usage-based access control."),
 ("subscription-billing-calculation-api","Subscription Billing Calculation API",2,195,973.05,3250,
  "Tiered billing with Decimal precision, overage pricing, discount application, and idempotent usage recording.",
  "SaaS billing teams."),
 ("asset-registry-api","Asset Registry API",2,195,973.05,3250,
  "Asset lifecycle management, depreciation tracking, compliance document submission, expiry alerts, and content-hash integrity verification.",
  "Operations teams managing physical or regulated assets."),
 ("logistics-tracking-api","Logistics Tracking API",2,195,973.05,3250,
  "Shipment tracking with location events, carrier assignment, estimated delivery, exception handling, and proof-of-delivery recording.",
  "Logistics providers and e-commerce fulfillment."),
 ("vendor-compliance-api","Vendor Compliance API",2,195,973.05,3250,
  "Vendor onboarding, compliance document submission with expiry tracking, compliance scoring, risk tier classification, and aggregate reporting.",
  "Procurement and compliance teams."),
 ("equipment-maintenance-api","Equipment Maintenance API",3,195,648.05,2275,
  "Maintenance schedules, work orders, technician assignment, overdue detection, and parts tracking.",
  "Facilities management and manufacturing operations."),
 ("task-scheduling-api","Task Scheduling API",3,195,648.05,2275,
  "Task creation with dependency management, DAG cycle detection, priority scheduling, retry logic, and failure handling.",
  "Job scheduling and workflow automation platforms."),
]

def money(n): return f"${n:,.2f}".removesuffix(".00")
def esc(s): return html.escape(s)

def head(title, desc, depth=0):
    prefix = "../" * depth
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} — JAVA1KIND™ MINI-API</title>
<meta name="description" content="{esc(desc)}">
<link rel="stylesheet" href="{prefix}assets/styles.css">
</head><body>
<header class="site-header"><div class="wrap nav">
<a class="brand" href="{prefix}index.html">JAVA1KIND<sup>™</sup> <span>MINI-API</span></a>
<nav><a href="{prefix}catalog/index.html">Catalog</a><a href="{prefix}pricing/index.html">Pricing</a><a href="{prefix}about/index.html">About</a><a class="btn small" href="{prefix}contact/index.html">Request Purchase</a></nav>
</div></header><main>"""

def foot(depth=0):
    return f"""</main><footer><div class="wrap foot">
<div><strong>JAVA1KIND™ MINI-API</strong><br><span class="muted">Production-ready API backends. Tested. Delivered.</span></div>
<div class="muted">Copyright © {YEAR} JAVA1KIND™. All Rights Reserved.<br>Owner: Devin B. Royal</div>
</div></footer><script src="{'../'*depth}assets/main.js"></script></body></html>
<!-- Copyright © {YEAR} Devin B. Royal. All Rights Reserved. -->"""

def write(path, content):
    full = os.path.join(SITE, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as f: f.write(content)

def card(p, depth=1):
    slug,name,tier,ind,team,ent,desc,aud = p
    prefix = "../"*depth
    return f"""<article class="card"><div class="card-top"><span class="badge">Tier {tier}</span><span class="price">from {money(ind)}</span></div>
<h3>{esc(name)}</h3><p>{esc(desc)}</p><p class="aud">For: {esc(aud)}</p>
<a class="btn ghost" href="{prefix}products/{slug}/index.html">View Details</a></article>"""

def build():
    if os.path.exists(SITE): shutil.rmtree(SITE)
    os.makedirs(os.path.join(SITE,"assets"), exist_ok=True)

    # Home
    cats = "".join(card(p, depth=0) for p in PRODUCTS[:6])
    home = head("Production-ready API backends. Tested. Delivered.",
                "17 production-ready API backends. Each one authenticated, tenant-isolated, persistent, and independently tested.", depth=0)
    home += f"""
<section class="hero"><div class="wrap hero-grid"><div>
<p class="eyebrow">JAVA1KIND™ MINI-API</p>
<h1>17 production-ready API backends. Each one authenticated, tenant-isolated, persistent, and independently tested. Buy the source, deploy in minutes.</h1>
<p class="lead">Production-ready API backends. Tested. Delivered.</p>
<div class="cta-row"><a class="btn" href="catalog/index.html">Browse the catalog</a><a class="btn ghost" href="contact/index.html">Request Purchase</a></div>
<p class="proof">375 acceptance tests passing across all products.</p>
</div><figure class="shot"><img src="assets/invoice-api-docs.png" alt="Invoice Management API — OpenAPI documentation showing its endpoints"><figcaption>Actual product documentation — Invoice Management API, OpenAPI 3.1</figcaption></figure></div></section>
<section class="wrap"><h2>How it works</h2><div class="grid3">
<div class="step"><span>1</span><h3>Pick a product</h3><p>Browse the catalog and choose the API backend that fits your project.</p></div>
<div class="step"><span>2</span><h3>Purchase</h3><p>Contact the owner, confirm the license tier, and complete purchase directly with the owner.</p></div>
<div class="step"><span>3</span><h3>Download ZIP and deploy</h3><p>Receive the source as a ZIP, install the dependencies, and deploy it in your own environment.</p></div></div></section>
<section class="wrap"><div class="section-head"><h2>Featured products</h2><a href="catalog/index.html">View all 17 products →</a></div><div class="grid">{cats}</div></section>
<section class="wrap honest"><h2>What you are buying</h2><p>Each product is an API backend only — no user interface is included. A developer is required to deploy and integrate it. Persistence uses SQLite, suitable for moderate workloads. Customization beyond the delivered specification requires regeneration from spec.</p></section>
"""
    home += foot(0)
    write("index.html", home)

    # Catalog
    allcards = "".join(card(p, depth=1) for p in PRODUCTS)
    cat = head("Product Catalog", "All 17 JAVA1KIND MINI-API products with tier and starting price.", depth=1)
    cat += f"""<section class="wrap page"><p class="eyebrow">Catalog</p><h1>All 17 products</h1>
<p class="lead">Every product includes the complete FastAPI source, dependencies, Dockerfile, and domain metadata. Prices below are the Individual tier; Team and Enterprise pricing is on each product page.</p>
<div class="filters" role="group" aria-label="Filter by tier"><button data-filter="all" class="chip active">All 17</button><button data-filter="1" class="chip">Tier 1</button><button data-filter="2" class="chip">Tier 2</button><button data-filter="3" class="chip">Tier 3</button></div>
<div class="grid" id="catalog-grid">"""
    # cards with data-tier wrapper handled by JS via badge text — add data attr by post-processing simple: use card then wrap
    cat += allcards
    cat += "</div></section>" + foot(1)
    # inject data-tier into articles
    for p in PRODUCTS:
        cat = cat.replace('<article class="card">', f'<article class="card" data-tier="{p[2]}">', 1)
    write("catalog/index.html", cat)

    # Product pages
    for p in PRODUCTS:
        slug,name,tier,ind,team,ent,desc,aud = p
        shot = ""
        if slug == "invoice-management-api":
            shot = '<figure class="shot wide"><img src="../../assets/invoice-api-docs.png" alt="Invoice Management API OpenAPI documentation"><figcaption>Invoice Management API — OpenAPI 3.1 documentation, as delivered.</figcaption></figure>'
        page = head(name, desc, depth=2)
        page += f"""<section class="wrap page"><p class="eyebrow">Tier {tier} · MINI-API</p><h1>{esc(name)}</h1>
<p class="lead">{esc(desc)}</p>{shot}
<h2>Who it is for</h2><p>{esc(aud)}</p>
<h2>What the buyer receives</h2><ul class="receive">
<li><code>main.py</code> — complete FastAPI Python application</li>
<li><code>requirements.txt</code> — pip installable dependencies (fastapi, uvicorn, pydantic)</li>
<li><code>Dockerfile</code> — ready to containerize</li>
<li><code>domain_metadata.json</code> — operations and entities reference</li>
<li>Technical support via email for 30 days</li></ul>
<h2>Pricing</h2><div class="table-wrap"><table><thead><tr><th></th><th>Individual</th><th>Team</th><th>Enterprise</th></tr></thead><tbody>
<tr><th>Price</th><td>{money(ind)}</td><td>{money(team)}</td><td>{money(ent)}</td></tr>
<tr><th>Developers</th><td>1</td><td>Up to 10</td><td>Unlimited</td></tr>
<tr><th>Use</th><td>Non-commercial or small scale</td><td>Commercial</td><td>Commercial</td></tr>
<tr><th>Support</th><td>Email 30 days</td><td>Email 60 days</td><td>Priority email 90 days</td></tr>
<tr><th>Source included</th><td>Yes</td><td>Yes</td><td>Yes</td></tr></tbody></table></div>
<p><a class="btn" href="../../contact/index.html?product={slug}">Request Purchase</a></p>
<h2>Minimum system requirements</h2><ul><li>Python 3.10+</li><li>512MB RAM</li><li>Any Linux/macOS/Windows environment that runs Python</li></ul>
<p class="muted">This product is an API backend only — no user interface is included. A developer is required to deploy and integrate it.</p>
</section>"""
        page += foot(2)
        write(f"products/{slug}/index.html", page)

    # Pricing
    pricing = head("Pricing", "MINI-API license tiers: Individual, Team, and Enterprise.", depth=1)
    pricing += f"""<section class="wrap page"><p class="eyebrow">Pricing</p><h1>License tiers</h1>
<div class="table-wrap"><table><thead><tr><th></th><th>Individual</th><th>Team</th><th>Enterprise</th></tr></thead><tbody>
<tr><th>Developers</th><td>1</td><td>Up to 10</td><td>Unlimited</td></tr>
<tr><th>Use</th><td>Non-commercial or small scale</td><td>Commercial</td><td>Commercial</td></tr>
<tr><th>Support</th><td>Email 30 days</td><td>Email 60 days</td><td>Priority email 90 days</td></tr>
<tr><th>Source included</th><td>Yes</td><td>Yes</td><td>Yes</td></tr>
<tr><th>Price range</th><td>$195</td><td>$648.05–$1,298.05</td><td>$2,275–$4,875</td></tr>
</tbody></table></div>
<p class="note">Exact price per product is shown on each product page. Enterprise pricing is negotiable for multi-product purchases.</p>
<p><a class="btn" href="../catalog/index.html">Browse products and exact prices</a></p></section>""" + foot(1)
    write("pricing/index.html", pricing)

    # About
    about = head("About", "What JAVA1KIND MINI-API is, who built it, and what makes it different.", depth=1)
    about += """<section class="wrap page"><p class="eyebrow">About</p><h1>About MINI-API</h1>
<p class="lead">JAVA1KIND™ MINI-API is a software manufacturing platform built by Devin B. Royal. Each API product in this catalog was generated by a deterministic compiler, then independently tested before release. You are not buying a template or a tutorial — you are buying a tested, working application.</p>
<p>375 acceptance tests passing across all products. Each product is authenticated, tenant-isolated, and persistent, and is delivered as complete source you deploy in your own environment.</p>
</section>""" + foot(1)
    write("about/index.html", about)

    # Contact
    options = "".join(f'<option value="{p[0]}">{esc(p[1])} — from {money(p[3])}</option>' for p in PRODUCTS)
    contact = head("Contact / Purchase", "Request a MINI-API product purchase.", depth=1)
    contact += f"""<section class="wrap page narrow"><p class="eyebrow">Contact / Purchase</p><h1>Request a purchase</h1>
<p class="lead">Tell us which product and license tier you want. The owner handles fulfillment manually — no payment is processed on this page.</p>
<form id="purchase-form"><label>Name<input required name="name" autocomplete="name"></label>
<label>Email<input required type="email" name="email" autocomplete="email"></label>
<label>Product interested in<select name="product" id="product-select"><option value="">Select a product…</option>{options}</select></label>
<label>License tier<select name="tier"><option>Individual</option><option>Team</option><option>Enterprise</option></select></label>
<label>Message<textarea name="message" rows="6"></textarea></label>
<button class="btn" type="submit">Send request by email</button>
<p class="muted small">Submitting opens your email client with the request pre-addressed to the owner. If that does not work, email <a href="mailto:{CONTACT_EMAIL}">{CONTACT_EMAIL}</a> directly.</p></form>
</section>""" + foot(1)
    write("contact/index.html", contact)

    # copy static assets
    src_assets = os.path.join(ROOT, "assets-src")
    for fn in os.listdir(src_assets):
        shutil.copy(os.path.join(src_assets, fn), os.path.join(SITE, "assets", fn))
    # copy screenshot
    src = os.path.expanduser("~/workspace/user/media_library/image/Screenshot_2026-11-28_at_3.44.56_AM.png")
    if os.path.exists(src): shutil.copy(src, os.path.join(SITE,"assets","invoice-api-docs.png"))

if __name__ == "__main__":
    build()
    print(f"Built {len(PRODUCTS)} products -> {SITE}")
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
