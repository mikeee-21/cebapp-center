import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Department, User
from apps.core.models import Notification, SystemActionLog
from apps.core.services import log_action, notify_role
from apps.inventory.models import ApplianceUnit, InventoryItem, ItemCategory, StockAdjustment, StockMovement
from apps.purchasing.models import (
    CanvassBatch,
    CanvassQuote,
    PurchaseOrder,
    PurchaseOrderItem,
    Supplier,
    SupplierCategory,
    SupplierInvoice,
)
from apps.receiving.models import Delivery, DeliveryItem, GoodsReceivedNote, ReturnCase, ReturnItem
from apps.requisitions.models import ItemRequest, ItemRequestLine, PurchaseRequisition, PurchaseRequisitionItem


DEFAULT_PRICES = {
    'Refrigerator': (Decimal('18500.00'), Decimal('21995.00')),
    'Washing Machine': (Decimal('14200.00'), Decimal('16995.00')),
    'Vacuum Cleaner': (Decimal('12500.00'), Decimal('14995.00')),
    'Rice Cooker': (Decimal('1450.00'), Decimal('1895.00')),
}


class Command(BaseCommand):
    help = 'Seed CebApp Center ERP with preserved real master data and realistic Option A workflow demo transactions.'

    @transaction.atomic
    def handle(self, *args, **options):
        self.stdout.write(self.style.NOTICE('Seeding CebApp Center ERP (Option A Lean Architecture)...'))

        # 1. Departments (Lean 4-Department Structure — NO Requisition Dept, NO Property Custodian Dept)
        dept_defs = [
            ('ADMIN', 'System Administration', 'IT & User/Role Administration'),
            ('MGMT', 'Top Management', 'Executive Approval & Financial Oversight'),
            ('PURCH', 'Purchasing Department', 'Vendor Management, Canvassing (RFQ) & Purchase Orders'),
            ('INV', 'Inventory & Receiving', 'Stock Monitoring, Purchase Requisitions, Receiving Inspection & Stock Ledger'),
        ]
        depts = {}
        for code, name, desc in dept_defs:
            dept, _ = Department.objects.update_or_create(
                code=code, defaults={'name': name, 'description': desc, 'is_active': True}
            )
            depts[code] = dept

        # 2. Demo Users (One per role for instant testing)
        user_defs = [
            ('superadmin', 'Admin123!', 'Maria', 'Santos', 'admin@cebappcenter.ph', User.Role.SUPER_ADMIN, depts['ADMIN'], True),
            ('manager', 'Manager123!', 'Roberto', 'Villanueva', 'manager@cebappcenter.ph', User.Role.TOP_MANAGEMENT, depts['MGMT'], False),
            ('purchasing', 'Purch123!', 'Kenneth', 'Mendoza', 'purchasing@cebappcenter.ph', User.Role.PURCHASING, depts['PURCH'], False),
            ('inventory', 'Invent123!', 'Juan', 'Dela Cruz', 'inventory@cebappcenter.ph', User.Role.INVENTORY, depts['INV'], False),
        ]
        users = {}
        for uname, pw, fn, ln, email, role, dept, is_su in user_defs:
            u, created = User.objects.get_or_create(
                username=uname,
                defaults={
                    'first_name': fn,
                    'last_name': ln,
                    'email': email,
                    'role': role,
                    'department': dept,
                    'is_staff': is_su,
                    'is_superuser': is_su,
                },
            )
            if created:
                u.set_password(pw)
                u.save()
            users[role] = u

        # 3. Load Preserved Master Data from Legacy DB Export
        fixture_path = Path(settings.BASE_DIR) / 'apps' / 'core' / 'fixtures' / 'master_data.json'
        with open(fixture_path, 'r', encoding='utf-8') as f:
            master = json.load(f)

        cat_map = {}
        for cat_name in master['categories']:
            cat, _ = ItemCategory.objects.get_or_create(name=cat_name)
            cat_map[cat_name] = cat

        sup_map = {}
        for s in master['suppliers']:
            sup, _ = Supplier.objects.update_or_create(
                name=s['name'],
                defaults={
                    'contact_person': s['contact_person'],
                    'contact_number': s['contact_number'],
                    'email': s['email'],
                    'address': s['address'],
                    'business_type': s['business_type'] or 'Appliance Distributor',
                    'specialty': s['specialty'],
                    'is_active': True,
                    'created_by': users[User.Role.PURCHASING],
                },
            )
            sup_map[sup.name] = sup
            for link in s.get('categories', []):
                cat = cat_map.get(link['category'])
                if cat:
                    SupplierCategory.objects.update_or_create(
                        supplier=sup,
                        category=cat,
                        defaults={'best_rate': Decimal(str(link['best_rate'])) if link['best_rate'] else None},
                    )

        item_map = {}
        for row in master['items']:
            cost = Decimal(str(row['cost_price']))
            sell = Decimal(str(row['selling_price']))
            if cost == 0 and row['name'] in DEFAULT_PRICES:
                cost, sell = DEFAULT_PRICES[row['name']]
            item, created = InventoryItem.objects.update_or_create(
                sku=row['sku'],
                defaults={
                    'name': row['name'],
                    'brand': row['brand'],
                    'model_number': row['model'],
                    'description': row['description'],
                    'unit_of_measure': row['unit_of_measure'] or 'unit',
                    'category': cat_map.get(row['category']),
                    'current_stock': row['current_stock'],
                    'reorder_level': 5,
                    'max_stock_level': 40,
                    'cost_price': cost,
                    'selling_price': sell,
                    'is_active': row['is_active'],
                },
            )
            item_map[item.sku] = item
            if created and item.current_stock > 0:
                StockMovement.objects.create(
                    reference_code=f'OPEN-{item.sku}',
                    item=item,
                    movement_type=StockMovement.MovementType.ADJUSTMENT,
                    reason=StockMovement.IssuanceReason.OPENING,
                    qty_in=item.current_stock,
                    balance_after=item.current_stock,
                    unit_cost=item.cost_price,
                    notes='Preserved opening stock balance from CebApp Center masterlist.',
                    performed_by=users[User.Role.INVENTORY],
                )

        # 4. Seed Clean Sample Workflow Transactions (idempotent check)
        if not PurchaseRequisition.objects.exists():
            today = timezone.localdate()
            inv_user = users[User.Role.INVENTORY]
            purch_user = users[User.Role.PURCHASING]
            mgmt_user = users[User.Role.TOP_MANAGEMENT]

            sup_pana = sup_map.get('Panasonic Appliance Solutions') or Supplier.objects.first()
            sup_sharp = sup_map.get('Sharp Appliance Distributor') or Supplier.objects.first()
            sup_hana = sup_map.get('Hanabishi Accredited Supplier') or Supplier.objects.first()
            sup_lg = sup_map.get('LG Home Appliance Supply Hub') or Supplier.objects.first()

            # Scenario A: Pending Consolidated Management Approval (shows live quote comparison!)
            pr1 = PurchaseRequisition.objects.create(
                code='PR-20261227-0001',
                title='Q1 Cooling & Kitchen Low-Stock Replenishment',
                priority=PurchaseRequisition.Priority.URGENT,
                needed_by_date=today + timedelta(days=10),
                status=PurchaseRequisition.Status.PENDING_APPROVAL,
                remarks='Electric Kettle is out of stock (0) and Panasonic AC is below reorder threshold (4/5).',
                requested_by=inv_user,
                requesting_department=depts['INV'],
            )
            ac_item = item_map.get('2025-50-INV-04')
            kettle_item = item_map.get('2025-50-INV-11')
            pri1 = PurchaseRequisitionItem.objects.create(
                requisition=pr1, inventory_item=ac_item, category=ac_item.category if ac_item else None,
                item_name=ac_item.name, brand=ac_item.brand, model_number=ac_item.model_number, quantity=8,
                specifications='Inverter Split-Type 1.5HP replenishment',
            )
            pri2 = PurchaseRequisitionItem.objects.create(
                requisition=pr1, inventory_item=kettle_item, category=kettle_item.category if kettle_item else None,
                item_name=kettle_item.name, brand=kettle_item.brand, model_number=kettle_item.model_number, quantity=15,
                specifications='Out of stock — urgent showroom restock',
            )

            rfq1 = CanvassBatch.objects.create(
                code='RFQ-20261227-0001',
                requisition=pr1,
                status=CanvassBatch.Status.PENDING_APPROVAL,
                created_by=purch_user,
            )
            rfq1.invited_suppliers.set([sup_pana, sup_sharp, sup_hana])
            CanvassQuote.objects.create(canvass_batch=rfq1, requisition_item=pri1, supplier=sup_pana, unit_price=Decimal('30500.00'), lead_time_days=4, notes='Direct distributor warranty')
            CanvassQuote.objects.create(canvass_batch=rfq1, requisition_item=pri1, supplier=sup_sharp, unit_price=Decimal('31400.00'), lead_time_days=3, notes='Express delivery')
            CanvassQuote.objects.create(canvass_batch=rfq1, requisition_item=pri2, supplier=sup_hana, unit_price=Decimal('3750.00'), lead_time_days=3, notes='Free Cebu City shipping')
            CanvassQuote.objects.create(canvass_batch=rfq1, requisition_item=pri2, supplier=sup_sharp, unit_price=Decimal('3950.00'), lead_time_days=5, notes='Standard terms')

            # Scenario B: Approved & In-Transit PO ready for Inventory Receiving Inspection!
            pr2 = PurchaseRequisition.objects.create(
                code='PR-20261220-0001',
                title='Refrigerator & Microwave Restock',
                priority=PurchaseRequisition.Priority.NORMAL,
                status=PurchaseRequisition.Status.APPROVED,
                requested_by=inv_user,
                requesting_department=depts['INV'],
            )
            ref_item = item_map.get('2025-50-INV-05')
            mw_item = item_map.get('2025-49-INV-01')
            pri3 = PurchaseRequisitionItem.objects.create(
                requisition=pr2, inventory_item=ref_item, category=ref_item.category if ref_item else None,
                item_name=ref_item.name, brand=ref_item.brand, model_number=ref_item.model_number, quantity=6,
            )
            rfq2 = CanvassBatch.objects.create(
                code='RFQ-20261220-0001', requisition=pr2, status=CanvassBatch.Status.APPROVED,
                created_by=purch_user, approved_by=mgmt_user, approved_at=timezone.now() - timedelta(days=3),
            )
            rfq2.invited_suppliers.set([sup_lg])
            CanvassQuote.objects.create(canvass_batch=rfq2, requisition_item=pri3, supplier=sup_lg, unit_price=Decimal('44500.00'), lead_time_days=5, is_selected=True)

            po1 = PurchaseOrder.objects.create(
                code='PO-20261221-0001', canvass_batch=rfq2, requisition=pr2, supplier=sup_lg,
                status=PurchaseOrder.Status.IN_TRANSIT, expected_delivery_date=today + timedelta(days=2),
                ordered_at=timezone.now() - timedelta(days=2), approved_by=mgmt_user, issued_by=purch_user,
            )
            PurchaseOrderItem.objects.create(
                purchase_order=po1, requisition_item=pri3, inventory_item=ref_item,
                item_name=ref_item.name, brand=ref_item.brand, model_number=ref_item.model_number,
                quantity_ordered=6, unit_price=Decimal('44500.00'),
            )

            # Scenario C: Completed PO with GRN & Discrepancy Return Case example
            pr3 = PurchaseRequisition.objects.create(
                code='PR-20261215-0001', title='Microwave Oven Restock', status=PurchaseRequisition.Status.APPROVED,
                requested_by=inv_user, requesting_department=depts['INV'],
            )
            pri4 = PurchaseRequisitionItem.objects.create(
                requisition=pr3, inventory_item=mw_item, category=mw_item.category if mw_item else None,
                item_name=mw_item.name, brand=mw_item.brand, model_number=mw_item.model_number, quantity=5,
            )
            rfq3 = CanvassBatch.objects.create(
                code='RFQ-20261215-0001', requisition=pr3, status=CanvassBatch.Status.APPROVED,
                created_by=purch_user, approved_by=mgmt_user, approved_at=timezone.now() - timedelta(days=8),
            )
            rfq3.invited_suppliers.set([sup_pana])
            CanvassQuote.objects.create(canvass_batch=rfq3, requisition_item=pri4, supplier=sup_pana, unit_price=Decimal('2450.00'), lead_time_days=3, is_selected=True)

            po2 = PurchaseOrder.objects.create(
                code='PO-20261216-0001', canvass_batch=rfq3, requisition=pr3, supplier=sup_pana,
                status=PurchaseOrder.Status.PARTIALLY_RECEIVED, expected_delivery_date=today - timedelta(days=2),
                ordered_at=timezone.now() - timedelta(days=7), approved_by=mgmt_user, issued_by=purch_user,
            )
            po2_item = PurchaseOrderItem.objects.create(
                purchase_order=po2, requisition_item=pri4, inventory_item=mw_item,
                item_name=mw_item.name, brand=mw_item.brand, model_number=mw_item.model_number,
                quantity_ordered=5, quantity_received=4, unit_price=Decimal('2450.00'),
            )
            deliv = Delivery.objects.create(
                code='DEL-20261219-0001', purchase_order=po2, supplier_dr_number='PANA-DR-90412',
                status=Delivery.Status.PARTIAL, has_discrepancy=True,
                remarks='4 units intact; 1 unit had dented door panel.', received_by=inv_user,
            )
            DeliveryItem.objects.create(
                delivery=deliv, po_item=po2_item, qty_delivered=5, qty_accepted=4, qty_rejected=1,
                rejection_reason='Dented door panel upon unboxing',
            )
            grn = GoodsReceivedNote.objects.create(
                code='GRN-20261219-0001', delivery=deliv, grn_type=GoodsReceivedNote.Type.PARTIAL,
                stocked_in=True, remarks='4 units stocked in; 1 rejected.', issued_by=inv_user,
            )
            rc = ReturnCase.objects.create(
                code='RET-20261219-0001', delivery=deliv, purchase_order=po2, supplier=sup_pana,
                status=ReturnCase.Status.WITH_SUPPLIER, reason='Microwave Oven (1): Dented door panel upon unboxing',
                resolution_notes='Supplier scheduled replacement unit for next truck.', initiated_by=inv_user,
            )
            ReturnItem.objects.create(return_case=rc, po_item=po2_item, item_name=mw_item.name, quantity=1, detail='Dented door panel')

            # Scenario D: Freshly Submitted PR waiting for Purchasing to Start Canvassing
            pr4 = PurchaseRequisition.objects.create(
                code='PR-20261227-0002', title='Electric Fans & Blenders Restock', status=PurchaseRequisition.Status.SUBMITTED,
                requested_by=inv_user, requesting_department=depts['INV'],
                remarks='Both SKUs are below reorder level of 5.',
            )
            for sku in ('2025-49-INV-02', '2025-49-INV-03'):
                it = item_map.get(sku)
                if it:
                    PurchaseRequisitionItem.objects.create(
                        requisition=pr4, inventory_item=it, category=it.category,
                        item_name=it.name, brand=it.brand, model_number=it.model_number, quantity=10,
                    )

            log_action(module=SystemActionLog.Module.CANVASS, action='seed_demo', description='Seeded CebApp Center ERP demo environment with preserved master data.', user=users[User.Role.SUPER_ADMIN])
            notify_role(role=User.Role.TOP_MANAGEMENT, module=SystemActionLog.Module.CANVASS, message='Consolidated Approval Needed: RFQ-20261227-0001 (Q1 Cooling & Kitchen Low-Stock Replenishment).', level=Notification.Level.URGENT, record_ref='RFQ-20261227-0001', link_url=f'/purchasing/approvals/{rfq1.id}/')
            notify_role(role=User.Role.PURCHASING, module=SystemActionLog.Module.REQUISITION, message='New PR-20261227-0002 (Electric Fans & Blenders Restock) awaiting canvassing.', level=Notification.Level.INFO, record_ref='PR-20261227-0002', link_url=f'/requisitions/{pr4.id}/')
            notify_role(role=User.Role.INVENTORY, module=SystemActionLog.Module.PO, message='PO-20261221-0001 (LG Home Appliance Supply Hub) is In Transit and ready for receiving.', level=Notification.Level.INFO, record_ref='PO-20261221-0001', link_url=f'/receiving/inspect/{po1.id}/')

        # 5. Seed Internal Item Requests (idempotent check)
        if not ItemRequest.objects.exists():
            mgmt_user = users[User.Role.TOP_MANAGEMENT]
            purch_user = users[User.Role.PURCHASING]
            fan_item = item_map.get('2025-49-INV-03')
            kettle_item = item_map.get('2025-50-INV-11')

            if fan_item:
                ir1 = ItemRequest.objects.create(
                    code='REQ-20261227-0001',
                    purpose='Executive Office Cooling',
                    priority=ItemRequest.Priority.NORMAL,
                    status=ItemRequest.Status.PENDING,
                    remarks='Needed for Top Management meeting room.',
                    requested_by=mgmt_user,
                    requesting_department=depts['MGMT'],
                )
                ItemRequestLine.objects.create(
                    item_request=ir1,
                    inventory_item=fan_item,
                    category=fan_item.category,
                    item_name=fan_item.name,
                    brand=fan_item.brand,
                    model_number=fan_item.model_number,
                    quantity_requested=1,
                    notes='In stock — ready for Inventory to release & deduct.',
                )
                notify_role(
                    role=User.Role.INVENTORY,
                    module=SystemActionLog.Module.REQUISITION,
                    message=f'New Internal Item Request {ir1.code} from {mgmt_user.full_name} (Top Management) — Executive Office Cooling.',
                    level=Notification.Level.INFO,
                    record_ref=ir1.code,
                    link_url=f'/requisitions/internal/{ir1.id}/',
                )

            if kettle_item:
                ir2 = ItemRequest.objects.create(
                    code='REQ-20261227-0002',
                    purpose='Purchasing Pantry Replacement Kettle',
                    priority=ItemRequest.Priority.NORMAL,
                    status=ItemRequest.Status.PENDING,
                    remarks='Current pantry kettle stopped working.',
                    requested_by=purch_user,
                    requesting_department=depts['PURCH'],
                )
                ItemRequestLine.objects.create(
                    item_request=ir2,
                    inventory_item=kettle_item,
                    category=kettle_item.category,
                    item_name=kettle_item.name,
                    brand=kettle_item.brand,
                    model_number=kettle_item.model_number,
                    quantity_requested=1,
                    notes='Out of stock (0) — ready for Inventory to Convert to PR.',
                )

        # 6. Seed Cycle Count Adjustment, Serial/Warranty Units, and 3-Way Matched Supplier Invoice
        today = timezone.localdate()
        inv_user = users[User.Role.INVENTORY]
        purch_user = users[User.Role.PURCHASING]
        if not StockAdjustment.objects.exists():
            tv_item = item_map.get('2025-50-INV-06')
            if tv_item:
                StockAdjustment.objects.create(
                    code='ADJ-20261227-0001',
                    item=tv_item,
                    system_qty=tv_item.current_stock,
                    counted_qty=max(0, tv_item.current_stock - 1),
                    variance=-1,
                    reason=StockAdjustment.Reason.CYCLE_COUNT,
                    notes='Year-end physical warehouse audit found 1 display unit with cracked screen.',
                    status=StockAdjustment.Status.PENDING,
                    submitted_by=inv_user,
                )

        if not ApplianceUnit.objects.exists():
            ac_item = item_map.get('2025-50-INV-04')
            mw_item = item_map.get('2025-49-INV-01')
            sup_pana = sup_map.get('Panasonic Appliance Solutions')
            grn_mw = GoodsReceivedNote.objects.first()
            unit_rows = []
            if ac_item:
                unit_rows.extend([
                    ApplianceUnit(serial_number='PANA-AC-2026-001', item=ac_item, supplier=sup_pana, received_date=today - timedelta(days=20), warranty_months=24, warranty_expiry_date=today + timedelta(days=700), status=ApplianceUnit.Status.IN_STOCK, registered_by=inv_user),
                    ApplianceUnit(serial_number='PANA-AC-2026-002', item=ac_item, supplier=sup_pana, received_date=today - timedelta(days=45), warranty_months=24, warranty_expiry_date=today + timedelta(days=675), status=ApplianceUnit.Status.SOLD, customer_or_recipient='Carlos Reyes (SI #8812)', registered_by=inv_user),
                ])
            if mw_item:
                unit_rows.extend([
                    ApplianceUnit(serial_number='PANA-MW-2026-101', item=mw_item, supplier=sup_pana, grn=grn_mw, received_date=today - timedelta(days=8), warranty_months=12, warranty_expiry_date=today + timedelta(days=352), status=ApplianceUnit.Status.IN_STOCK, registered_by=inv_user),
                    ApplianceUnit(serial_number='PANA-MW-2026-102', item=mw_item, supplier=sup_pana, grn=grn_mw, received_date=today - timedelta(days=8), warranty_months=12, warranty_expiry_date=today + timedelta(days=352), status=ApplianceUnit.Status.IN_STOCK, registered_by=inv_user),
                ])
            if unit_rows:
                ApplianceUnit.objects.bulk_create(unit_rows)

        if not SupplierInvoice.objects.exists():
            po_partial = PurchaseOrder.objects.filter(code='PO-20261216-0001').first()
            if po_partial:
                grn_mw = GoodsReceivedNote.objects.filter(delivery__purchase_order=po_partial).first()
                inv = SupplierInvoice(
                    invoice_number='PANA-INV-2026-4410',
                    purchase_order=po_partial,
                    supplier=po_partial.supplier,
                    grn=grn_mw,
                    invoice_amount=Decimal('9800.00'),  # Exact match for 4 accepted x ₱2,450!
                    invoice_date=today - timedelta(days=5),
                    due_date=today + timedelta(days=25),
                    notes='Billed for 4 accepted units (Net 30 terms).',
                    recorded_by=purch_user,
                )
                inv.evaluate_three_way_match()
                inv.save()

        self.stdout.write(self.style.SUCCESS(
            f'Done! Seeded {ItemCategory.objects.count()} categories, {Supplier.objects.count()} suppliers, '
            f'{InventoryItem.objects.count()} inventory items, and 4 role demo accounts.'
        ))
