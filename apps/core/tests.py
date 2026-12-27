import json
import sys
from decimal import Decimal

import django
from django.core import mail
from django.template.context import BaseContext
from django.test import Client, TestCase
from django.urls import reverse

# Python 3.14 compatibility shim for Django 5.1 TestClient template context copy
if sys.version_info >= (3, 14) and django.VERSION < (5, 2):
    def _py314_base_context_copy(self):
        duplicate = object.__new__(self.__class__)
        duplicate.__dict__ = self.__dict__.copy()
        duplicate.dicts = self.dicts[:]
        return duplicate

    BaseContext.__copy__ = _py314_base_context_copy

from apps.accounts.models import Department, User
from apps.core.models import Notification
from apps.inventory.models import ApplianceUnit, InventoryItem, ItemCategory, StockAdjustment, StockMovement
from apps.purchasing.models import CanvassBatch, CanvassQuote, PurchaseOrder, Supplier, SupplierInvoice
from apps.receiving.models import GoodsReceivedNote, ReturnCase
from apps.requisitions.models import ItemRequest, PurchaseRequisition


class CebAppERPEndToEndTests(TestCase):
    def setUp(self):
        self.dept_inv = Department.objects.create(code='INV', name='Inventory & Receiving')
        self.dept_pur = Department.objects.create(code='PUR', name='Purchasing')
        self.dept_mgt = Department.objects.create(code='MGT', name='Top Management')
        self.dept_adm = Department.objects.create(code='ADM', name='Administration')

        self.u_inv = User.objects.create_user('inv_user', 'inv@test.ph', 'Pass1234!', role=User.Role.INVENTORY, department=self.dept_inv)
        self.u_pur = User.objects.create_user('pur_user', 'pur@test.ph', 'Pass1234!', role=User.Role.PURCHASING, department=self.dept_pur)
        self.u_mgt = User.objects.create_user('mgt_user', 'mgt@test.ph', 'Pass1234!', role=User.Role.TOP_MANAGEMENT, department=self.dept_mgt)
        self.u_adm = User.objects.create_user('adm_user', 'adm@test.ph', 'Pass1234!', role=User.Role.SUPER_ADMIN, department=self.dept_adm)

        self.cat = ItemCategory.objects.create(name='Air Conditioner')
        self.item = InventoryItem.objects.create(
            sku='TEST-AC-01', name='Air Conditioner', brand='Panasonic', model_number='CS-12',
            category=self.cat, current_stock=2, reorder_level=5, max_stock_level=30,
            cost_price=Decimal('30000.00'), selling_price=Decimal('34000.00'),
        )
        self.sup_a = Supplier.objects.create(name='Panasonic Solutions', email='a@test.ph')
        self.sup_b = Supplier.objects.create(name='Sharp Hub', email='b@test.ph')

    def test_strict_rbac_segregation_of_duties(self):
        c = Client()
        # Inventory user CANNOT access Super Admin user list, Purchasing suppliers, or Management approval queue
        c.force_login(self.u_inv)
        self.assertEqual(c.get(reverse('accounts:user_list')).status_code, 403)
        self.assertEqual(c.get(reverse('purchasing:supplier_list')).status_code, 403)
        self.assertEqual(c.get(reverse('purchasing:approval_queue')).status_code, 403)

        # Purchasing user CANNOT access Inventory Stock-Out or Management Approval Queue
        c.force_login(self.u_pur)
        self.assertEqual(c.get(reverse('inventory:stock_out')).status_code, 403)
        self.assertEqual(c.get(reverse('purchasing:approval_queue')).status_code, 403)

        # Top Management CANNOT create users or stock out inventory
        c.force_login(self.u_mgt)
        self.assertEqual(c.get(reverse('accounts:user_list')).status_code, 403)
        self.assertEqual(c.get(reverse('inventory:stock_out')).status_code, 403)

        # Authorized roles render cleanly with 200 OK
        c.force_login(self.u_adm)
        self.assertEqual(c.get(reverse('accounts:user_list')).status_code, 200)
        self.assertEqual(c.get(reverse('core:audit_logs')).status_code, 200)
        c.force_login(self.u_pur)
        self.assertEqual(c.get(reverse('purchasing:supplier_list')).status_code, 200)
        self.assertEqual(c.get(reverse('purchasing:canvass_list')).status_code, 200)
        c.force_login(self.u_mgt)
        self.assertEqual(c.get(reverse('purchasing:approval_queue')).status_code, 200)
        c.force_login(self.u_inv)
        self.assertEqual(c.get(reverse('inventory:item_list')).status_code, 200)
        self.assertEqual(c.get(reverse('receiving:delivery_list')).status_code, 200)

    def test_full_option_a_procurement_to_direct_stock_in_workflow(self):
        c = Client()

        # 1. Inventory creates a PR directly (no Requisition Dept middleman!)
        c.force_login(self.u_inv)
        resp = c.post(
            reverse('requisitions:create_api'),
            data=json.dumps({
                'title': 'Restock Panasonic AC',
                'priority': 'urgent',
                'items': [{
                    'inventory_item_id': self.item.id,
                    'item_name': self.item.name,
                    'brand': self.item.brand,
                    'model_number': self.item.model_number,
                    'quantity': 10,
                }],
            }),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        pr_id = resp.json()['id']
        pr = PurchaseRequisition.objects.get(id=pr_id)
        self.assertEqual(pr.status, PurchaseRequisition.Status.SUBMITTED)

        # 2. Purchasing starts Canvassing (RFQ) and records 2 supplier quotes
        c.force_login(self.u_pur)
        resp = c.post(reverse('purchasing:canvass_create', args=[pr_id]))
        self.assertEqual(resp.status_code, 200)
        batch_id = resp.json()['id']

        req_item = pr.items.first()
        c.post(
            reverse('purchasing:canvass_save_quote', args=[batch_id]),
            data=json.dumps({'requisition_item_id': req_item.id, 'supplier_id': self.sup_a.id, 'unit_price': '29500.00', 'lead_time_days': 4}),
            content_type='application/json',
        )
        c.post(
            reverse('purchasing:canvass_save_quote', args=[batch_id]),
            data=json.dumps({'requisition_item_id': req_item.id, 'supplier_id': self.sup_b.id, 'unit_price': '31000.00', 'lead_time_days': 2}),
            content_type='application/json',
        )
        resp = c.post(reverse('purchasing:canvass_submit', args=[batch_id]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(CanvassBatch.objects.get(id=batch_id).status, CanvassBatch.Status.PENDING_APPROVAL)

        # 3. Top Management performs Single Consolidated Approval -> auto-generates PO
        c.force_login(self.u_mgt)
        winning_quote = CanvassQuote.objects.get(canvass_batch_id=batch_id, supplier=self.sup_a)
        resp = c.post(
            reverse('purchasing:approval_approve', args=[batch_id]),
            data=json.dumps({'selections': {str(req_item.id): winning_quote.id}, 'decision_notes': 'Approved lowest bid'}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        po = PurchaseOrder.objects.get(canvass_batch_id=batch_id)
        self.assertEqual(po.supplier, self.sup_a)
        self.assertEqual(po.total_amount, Decimal('295000.00'))

        # 4. Purchasing marks PO Ordered -> In Transit
        c.force_login(self.u_pur)
        self.assertEqual(
            c.post(reverse('purchasing:po_update_status', args=[po.id]), data=json.dumps({'status': 'ordered'}), content_type='application/json').status_code,
            200,
        )
        self.assertEqual(
            c.post(reverse('purchasing:po_update_status', args=[po.id]), data=json.dumps({'status': 'in_transit'}), content_type='application/json').status_code,
            200,
        )

        # 5. Inventory receives delivery with 8 accepted & 2 rejected -> GRN + Direct Stock-In + Auto Return + Discrepancy Alert!
        c.force_login(self.u_inv)
        po_item = po.items.first()
        resp = c.post(
            reverse('receiving:inspect_po_submit', args=[po.id]),
            data={
                'supplier_dr_number': 'DR-88123',
                'remarks': '2 units had cracked casing',
                'items': json.dumps([{
                    'po_item_id': po_item.id,
                    'qty_accepted': 8,
                    'qty_rejected': 2,
                    'rejection_reason': 'Cracked casing',
                }]),
            },
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIsNotNone(data['return_code'])

        self.item.refresh_from_db()
        # Stock increased directly from 2 -> 10, cost updated to winning quote 29500!
        self.assertEqual(self.item.current_stock, 10)
        self.assertEqual(self.item.cost_price, Decimal('29500.00'))
        self.assertEqual(GoodsReceivedNote.objects.count(), 1)
        self.assertEqual(ReturnCase.objects.count(), 1)
        self.assertEqual(StockMovement.objects.filter(movement_type=StockMovement.MovementType.STOCK_IN).count(), 1)
        # Discrepancy alert sent to Purchasing and Top Management
        self.assertTrue(Notification.objects.filter(recipient=self.u_mgt, level=Notification.Level.WARNING).exists())
        self.assertTrue(Notification.objects.filter(recipient=self.u_pur, level=Notification.Level.WARNING).exists())

        # 6. Inventory records Stock-Out -> immutable ledger + low stock alert when dropping <= reorder_level (5)
        resp = c.post(
            reverse('inventory:stock_out_process'),
            data=json.dumps({'item_id': self.item.id, 'quantity': 6, 'reason': 'sales', 'recipient_label': 'SI #9901'}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        self.item.refresh_from_db()
        self.assertEqual(self.item.current_stock, 4)
        self.assertTrue(Notification.objects.filter(recipient=self.u_inv, level=Notification.Level.WARNING).exists())

    def test_internal_item_request_issue_and_convert_to_pr(self):
        c = Client()

        # 1. Top Management requests 1 in-stock Air Conditioner (stock = 2)
        c.force_login(self.u_mgt)
        resp = c.post(
            reverse('requisitions:item_request_create_api'),
            data=json.dumps({
                'purpose': 'Executive Office Cooling',
                'priority': 'normal',
                'items': [{'inventory_item_id': self.item.id, 'item_name': self.item.name, 'quantity': 1}],
            }),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        req_id = resp.json()['id']

        # Crucial ERP rule: submitting a request must NOT deduct stock yet!
        self.item.refresh_from_db()
        self.assertEqual(self.item.current_stock, 2)

        # Top Management cannot self-issue / deduct stock directly (403 RBAC)
        self.assertEqual(c.post(reverse('requisitions:item_request_issue', args=[req_id]), HTTP_X_REQUESTED_WITH='XMLHttpRequest').status_code, 403)

        # 2. Inventory Officer releases & deducts stock -> stock becomes 1 + StockMovement logged
        c.force_login(self.u_inv)
        resp = c.post(reverse('requisitions:item_request_issue', args=[req_id]), data=json.dumps({}), content_type='application/json')
        self.assertEqual(resp.status_code, 200)
        self.item.refresh_from_db()
        self.assertEqual(self.item.current_stock, 1)
        self.assertEqual(ItemRequest.objects.get(id=req_id).status, ItemRequest.Status.ISSUED)
        self.assertTrue(StockMovement.objects.filter(reference_code=ItemRequest.objects.get(id=req_id).code, qty_out=1).exists())

        # 3. Purchasing requests 5 units (only 1 in stock -> 4 short) -> Inventory converts shortfall to PR
        c.force_login(self.u_pur)
        resp = c.post(
            reverse('requisitions:item_request_create_api'),
            data=json.dumps({
                'purpose': 'Showroom Demo Units',
                'priority': 'urgent',
                'items': [{'inventory_item_id': self.item.id, 'item_name': self.item.name, 'quantity': 5}],
            }),
            content_type='application/json',
        )
        req2_id = resp.json()['id']

        c.force_login(self.u_inv)
        resp = c.post(reverse('requisitions:item_request_convert_pr', args=[req2_id]))
        self.assertEqual(resp.status_code, 200)
        req2 = ItemRequest.objects.get(id=req2_id)
        self.assertEqual(req2.status, ItemRequest.Status.IN_PROCUREMENT)
        self.assertIsNotNone(req2.linked_pr)
        # Shortfall quantity in generated PR should be exact: 5 requested - 1 live stock = 4
        self.assertEqual(req2.linked_pr.items.first().quantity, 4)

    def test_enterprise_features_adjustments_serials_invoices_emails_csv_charts(self):
        c = Client()

        # 1. Dashboard charts + CSV Exports + Password Reset form
        c.force_login(self.u_mgt)
        dash = c.get(reverse('core:dashboard'))
        self.assertEqual(dash.status_code, 200)
        self.assertIn('supplierSpendChart', dash.content.decode())

        self.assertEqual(c.get(reverse('inventory:export_valuation_csv')).status_code, 200)
        self.assertEqual(c.get(reverse('inventory:export_movements_csv')).status_code, 200)
        self.assertEqual(c.get(reverse('purchasing:export_po_csv')).status_code, 200)

        c.force_login(self.u_adm)
        self.assertEqual(c.get(reverse('core:export_audit_logs_csv')).status_code, 200)
        c.logout()
        self.assertEqual(c.get(reverse('accounts:password_reset')).status_code, 200)

        # 2. Cycle Count Stock Adjustment (Inventory submits -> stock unchanged -> Management approves -> stock updates!)
        c.force_login(self.u_inv)
        resp = c.post(
            reverse('inventory:adjustment_create'),
            data=json.dumps({'item_id': self.item.id, 'counted_qty': 5, 'reason': 'found_stock', 'notes': 'Found 3 units in backroom'}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        adj_id = resp.json()['id']
        self.item.refresh_from_db()
        self.assertEqual(self.item.current_stock, 2)  # unchanged until Management approves

        # Inventory cannot self-approve adjustment
        self.assertEqual(
            c.post(reverse('inventory:adjustment_review', args=[adj_id]), data=json.dumps({'decision': 'approve'}), content_type='application/json', HTTP_X_REQUESTED_WITH='XMLHttpRequest').status_code,
            403,
        )

        # Top Management approves -> stock jumps from 2 to 5 & immutable StockMovement created
        c.force_login(self.u_mgt)
        resp = c.post(
            reverse('inventory:adjustment_review', args=[adj_id]),
            data=json.dumps({'decision': 'approve', 'review_notes': 'Verified'}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        self.item.refresh_from_db()
        self.assertEqual(self.item.current_stock, 5)
        self.assertEqual(StockAdjustment.objects.get(id=adj_id).status, StockAdjustment.Status.APPROVED)

        # 3. Serial Number & Warranty Registration + Update
        c.force_login(self.u_inv)
        resp = c.post(
            reverse('inventory:unit_register'),
            data=json.dumps({'item_id': self.item.id, 'supplier_id': self.sup_a.id, 'serial_numbers': 'SN-001\nSN-002', 'warranty_months': 24}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(ApplianceUnit.objects.count(), 2)
        unit = ApplianceUnit.objects.get(serial_number='SN-001')
        self.assertTrue(unit.is_under_warranty)
        self.assertEqual(
            c.post(reverse('inventory:unit_update', args=[unit.id]), data=json.dumps({'status': 'sold', 'customer_or_recipient': 'Ana Cruz'}), content_type='application/json').status_code,
            200,
        )

        # 4. RFQ & PO Email Dispatch + 3-Way Matching Supplier Invoice & Payment
        pr = PurchaseRequisition.objects.create(code='PR-TEST-99', title='Email & Invoice Test', requested_by=self.u_inv)
        req_item = pr.items.create(inventory_item=self.item, item_name=self.item.name, quantity=2)
        cb = CanvassBatch.objects.create(code='RFQ-TEST-99', requisition=pr, created_by=self.u_pur)
        cb.invited_suppliers.add(self.sup_a)

        c.force_login(self.u_pur)
        mail.outbox.clear()
        resp = c.post(reverse('purchasing:canvass_email_suppliers', args=[cb.id]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)

        po = PurchaseOrder.objects.create(
            code='PO-TEST-99', canvass_batch=cb, requisition=pr, supplier=self.sup_a,
            status=PurchaseOrder.Status.COMPLETED, approved_by=self.u_mgt,
        )
        po.items.create(requisition_item=req_item, inventory_item=self.item, item_name=self.item.name, quantity_ordered=2, quantity_received=2, unit_price=Decimal('30000.00'))

        resp = c.post(reverse('purchasing:po_email_supplier', args=[po.id]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(mail.outbox), 2)

        # Record Supplier Invoice matching exact received value (2 x 30,000 = 60,000 -> 3-Way Matched!)
        resp = c.post(
            reverse('purchasing:invoice_create'),
            data={'purchase_order_id': po.id, 'invoice_number': 'SI-TEST-01', 'invoice_amount': '60000.00', 'invoice_date': '2026-12-27'},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['match_status'], SupplierInvoice.MatchStatus.MATCHED)
        inv_id = resp.json()['id']

        # Top Management records full payment -> PAID
        c.force_login(self.u_mgt)
        resp = c.post(
            reverse('purchasing:invoice_pay', args=[inv_id]),
            data=json.dumps({'amount_paid': '60000.00', 'payment_reference': 'BDO-99102'}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(SupplierInvoice.objects.get(id=inv_id).payment_status, SupplierInvoice.PaymentStatus.PAID)
