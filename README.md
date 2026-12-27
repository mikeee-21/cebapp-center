# CebApp Center ERP — Procurement & Inventory Management System (PIMS)

A modern, modular **Enterprise Resource Planning (ERP)** web application built with **Django 5**, **Tailwind CSS v4**, and **Alpine.js**, designed for an appliance retail and distribution business (**CebApp Center**).

The system streamlines end-to-end **Procure-to-Pay (P2P)** and **Inventory Control** operations using a lean **4-role architecture** that enforces **3-way Segregation of Duties (SoD)**—minimizing redundant departments and manual handoffs while maintaining strict financial and warehouse accountability.

---

## Core Architecture & Design Principles

- **Lean 4-Role Structure (No Redundant Middlemen):** Eliminates unnecessary departmental layers (such as a standalone Requisition Department). Instead, *requisitioning* is a built-in workflow capability: **Inventory** initiates Purchase Requisitions (PR) for stock replenishment, while **any department** can submit Internal Item Requests directly to Inventory.
- **3-Way Segregation of Duties:**
  - **Purchasing** manages suppliers, conducts canvassing (RFQ), and issues Purchase Orders—cannot approve POs or adjust inventory.
  - **Top Management** authorizes spend via a single consolidated approval gate, approves cycle-count variances, and records invoice payments—cannot unilaterally fabricate quotes or edit stock balances.
  - **Inventory & Receiving** monitors stock, inspects incoming supplier deliveries, and handles physical stock releases—cannot select suppliers, enter canvass quotes, or issue POs.
  - **Super Admin** administers user accounts, RBAC roles, and system audit trails.
- **Built-In Accountability Controls:**
  - Mandatory Supplier Delivery Receipt (DR) reference numbers (and optional scanned DR uploads) on every delivery inspection.
  - Automated **3-way discrepancy alerts** to Purchasing and Top Management whenever deliveries are short or units are rejected.
  - **Immutable Stock Movement Ledger**—stock quantities are never silently overwritten; every change creates a permanent ledger entry (`Stock-In`, `Stock-Out`, or Management-approved `Adjustment`).
  - Complete **Audit Trail** (`SystemActionLog`) and **Login Session Tracking** (`UserSession`).

---

## Key Features

### Inventory & Warehouse Management
- **Live Stock Monitoring & Reorder Alerts:** Per-item `reorder_level` and `max_stock_level` thresholds with automatic low-stock and out-of-stock indicators.
- **Stock-Out & Issuance Ledger:** Tracks sales fulfillment, showroom displays, branch transfers, internal releases, and write-offs with recipient/reference tagging.
- **Physical Cycle Count & Stock Adjustments:** Inventory submits physical count variances; **Top Management** must approve before stock balances update and post to the immutable ledger.
- **Appliance Serial Number & Warranty Registry:** Tracks individual big-ticket appliance serial numbers, linked GRNs/suppliers, warranty expiration dates, customer assignments, and warranty claims.
- **Pricing, Margins & Archiving:** Maintains unit cost, retail selling price, real-time profit margin calculations, and non-destructive SKU archiving/restoration.
- **Inventory Valuation & Movement Reports:** Cost value, retail value, projected gross profit, low-stock watchlist, printable view, and **Excel-ready CSV exports** (UTF-8 BOM).

### Internal Requests & Procurement (Procure-to-Pay)
- **Internal Item Requests (`REQ-`):** Any authorized department can request items with live stock visibility (no premature stock deduction). Inventory either **Releases & Deducts Stock** (generating a printable *Stock Issuance Slip*) or **Converts Shortfalls to a Purchase Requisition** in one click.
- **Purchase Requisitions (`PR-`):** Includes **1-Click Low Stock PR** auto-fill, custom/new SKU requests, and Purchasing triage (return-for-clarification before canvassing).
- **Supplier & Category Management:** Full vendor masterlist with multi-category tagging owned by Purchasing.
- **Supplier Canvassing / RFQ (`RFQ-`):** Side-by-side multi-supplier quotation comparison matrix highlighting lowest unit prices and lead times, plus **1-click SMTP email dispatch** to invited suppliers.
- **Consolidated Top Management Approval:** Single-step approval screen presenting PR context, live inventory levels, and competing supplier quotes—automatically splitting and generating official **Purchase Orders (`PO-`)** per winning supplier.
- **Purchase Order Tracking & Emailing:** Printable PO documents, status lifecycle (`Draft` → `Ordered` → `In Transit` → `Partially Received` → `Completed`), ETA tracking, 1-click supplier PO email dispatch, and CSV export.

### Receiving, Returns & Three-Way Matching
- **Delivery Inspection & Direct Stock-In (`DEL-` / `GRN-`):** Physical count inspection (full, partial, or rejected deliveries) with mandatory Supplier DR #, atomic **Goods Received Note (GRN)** generation, and **Direct Stock-In** updating inventory counts and latest cost prices.
- **Automated Supplier Returns (`RET-`):** Rejected or damaged units automatically open a linked Supplier Return Case tracked through resolution.
- **Supplier Invoicing & Three-Way Matching:** Matches **PO Amount ↔ GRN Received Value ↔ Supplier Invoice Amount** (flagging variances automatically) with Top Management payment recording (`Unpaid` → `Partial` → `Paid`).

### Analytics, Security & Administration
- **Interactive Role-Aware Dashboards:** KPI cards and live **Chart.js** visualizations (*Top Suppliers by PO Spend*, *Stock-In vs. Stock-Out*, and *Inventory Value by Category*).
- **Strict Role-Based Access Control (RBAC):** Built on Django's `AbstractUser` with enforced `@role_required` decorators and custom `403 Permission Denied` handling.
- **Token-Based Password Reset:** Secure email-based password reset powered by Django's authentication framework and configurable SMTP.
- **Audit & Session Logs:** Filterable system action logs (with CSV export) and login/logout session history for Super Admin.

---

## End-to-End Procurement Workflow

```mermaid
flowchart TD
    A["Inventory Low-Stock Alert or Dept Internal Item Request (REQ)"] --> B{"In Stock for Internal Request?"}
    B -- "Yes" --> C["Inventory Releases & Deducts Stock (Issuance Slip)"]
    B -- "No / Replenishment" --> D["Purchase Requisition (PR) Submitted to Purchasing"]
    D --> E["Purchasing Runs Supplier Canvassing (RFQ) & Compares Quotes"]
    E --> F["Top Management Single Consolidated Approval"]
    F --> G["System Auto-Generates Purchase Order(s) per Winning Supplier"]
    G --> H["Purchasing Issues PO & Tracks Delivery / In-Transit"]
    H --> I["Inventory Inspects Delivery + Uploads Supplier DR -> Issues GRN"]
    I -- "Accepted Units" --> J["Atomic Direct Stock-In + StockMovement Ledger"]
    I -- "Rejected Units" --> K["Auto-Open Supplier Return Case + Discrepancy Alert"]
    I --> L["Purchasing Records Supplier Invoice -> 3-Way Match -> Management Payment"]
```

---

## User Roles

| Role | Department | Primary Responsibilities |
| :--- | :--- | :--- |
| **Inventory Officer** | Inventory & Receiving | Stock monitoring, low-stock PRs, internal item fulfillment, delivery inspection (DR/GRN), direct stock-in, stock-out, pricing, serial/warranty registry, cycle count submissions |
| **Purchasing Officer** | Purchasing Department | Supplier & category management, PR triage, RFQ supplier canvassing, PO issuance & transit tracking, supplier invoicing, return coordination |
| **Top Management** | Top Management | Consolidated PR + quote approval, stock adjustment approvals, invoice payment recording, GRN discrepancy oversight, executive analytics & valuation reports |
| **Super Admin** | System Administration | User account lifecycle, role & department administration, system audit logs, login session monitoring |

---

## Tech Stack

- **Backend:** Python 3, Django 5 (`AbstractUser`, atomic ORM transactions, Django Auth & Mail)
- **Database:** SQLite (development) / PostgreSQL-ready via environment configuration
- **Frontend:** Tailwind CSS v4 (`@tailwindcss/cli`), Alpine.js 3, Chart.js 4, vanilla Fetch API (zero Bootstrap, zero jQuery)
- **Testing:** Django `TestCase` suite covering RBAC enforcement, end-to-end procurement, internal item requests, adjustments, serial tracking, 3-way invoicing, CSV exports, and email dispatch

---

## Project Structure

```text
cebapp-center/
├── Cebu_Appliance/         # Django settings (.env loader, SMTP, RBAC), root URLs
├── apps/
│   ├── accounts/           # Custom User (AbstractUser), Department, UserSession, RBAC, Password Reset
│   ├── core/               # Dashboard & Chart.js data, Audit Logs, Notifications, seed_demo, tests
│   ├── inventory/          # Categories, InventoryItem, StockMovement, StockAdjustment, ApplianceUnit, Reports & CSV
│   ├── requisitions/       # PurchaseRequisition (PR) & Internal ItemRequest (REQ)
│   ├── purchasing/         # Suppliers, CanvassBatch (RFQ), Quotes, Consolidated Approvals, POs, SupplierInvoice
│   └── receiving/          # Deliveries, Inspection, GoodsReceivedNote (GRN), Supplier ReturnCases
├── templates/              # Unified base.html shell + modular Tailwind/Alpine templates
├── static/                 # Tailwind v4 input.css, shared Fetch/CSRF api.js, brand assets
├── .env.example            # Environment variable template (SMTP & Django settings)
├── package.json            # Tailwind CSS v4 CLI build scripts
└── requirements.txt        # Python dependencies
```

---

## Local Development Setup

### 1. Clone & Install Dependencies

```powershell
git clone https://github.com/mikeee-21/cebapp-center.git
cd cebapp-center

# Python virtual environment
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

# Build Tailwind CSS v4 bundle
npm install
npm run css:build
```

### 2. Configure Environment Variables

Copy `.env.example` to `.env` and configure your local settings (and optional SMTP credentials for live password resets and supplier RFQ/PO emails; if omitted, emails safely print to the development console):

```powershell
copy .env.example .env
```

### 3. Migrate Database & Seed Sample Data

```powershell
python manage.py migrate
python manage.py seed_demo
```

`seed_demo` populates the appliance categories, distributor masterlist, sample inventory catalog, demo workflow scenarios, and sample role accounts across all 4 ERP roles. You can also create your own administrator account at any time via `python manage.py createsuperuser`.

### 4. Run Tests & Start the Server

```powershell
# Run automated test suite
python manage.py test

# Start development server
python manage.py runserver
```

For live Tailwind CSS recompilation while editing templates:

```powershell
npm run css:watch
```
