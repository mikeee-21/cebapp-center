# CebApp Center ERP — Procurement & Inventory Management System

A streamlined, modular Django ERP built with **Django 5**, **Tailwind CSS v4**, and **Alpine.js**, following a lean 4-role architecture with 3-way Segregation of Duties.

## Roles & Demo Credentials (`seed_demo`)

| Role | Department | Username | Password |
| :--- | :--- | :--- | :--- |
| **Super Admin** | System Administration | `superadmin` | `Admin123!` |
| **Top Management** | Top Management | `manager` | `Manager123!` |
| **Purchasing Officer** | Purchasing Department | `purchasing` | `Purch123!` |
| **Inventory Officer** | Inventory & Receiving | `inventory` | `Invent123!` |

## Local Development Setup

```powershell
# 1. Build Tailwind CSS v4 bundle
npm install
npm run css:build

# 2. Apply migrations and seed preserved master data + demo workflow
.venv\Scripts\python.exe manage.py migrate
.venv\Scripts\python.exe manage.py seed_demo

# 3. Run automated test suite
.venv\Scripts\python.exe manage.py test

# 4. Start development server
.venv\Scripts\python.exe manage.py runserver
```

For live Tailwind CSS recompilation while editing templates:
```powershell
npm run css:watch
```
