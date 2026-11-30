import tempfile
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import CashBookEntry, Voucher
from assistant.models import ScannedReceipt
from core.models import User, Warehouse
from inventory.models import Item, ItemGroup, Stock, Unit
from parties.models import LedgerEntry, Party
from purchase.models import PurchaseInvoice
from sales.models import SalesInvoice

# Tests run with DEBUG=False, where the manifest static storage needs a
# collectstatic run first; plain storage avoids that for rendering pages.
TEST_STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


@override_settings(STORAGES=TEST_STORAGES)
class BaseERPTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.wh_a = Warehouse.objects.create(name="Store A")
        cls.wh_b = Warehouse.objects.create(name="Store B")
        cls.owner = User.objects.create_user("owner", password="pw", role=User.Role.OWNER)
        cls.manager = User.objects.create_user("manager", password="pw", role=User.Role.MANAGER)
        cls.cashier = User.objects.create_user("cashier", password="pw", role=User.Role.CASHIER)
        cls.cashier.assigned_warehouses.add(cls.wh_a)
        cls.keeper = User.objects.create_user("keeper", password="pw", role=User.Role.STOCK_KEEPER)
        cls.keeper.assigned_warehouses.add(cls.wh_a)

        unit = Unit.objects.create(name="Piece", short_name="pc")
        group = ItemGroup.objects.create(name="General")
        cls.item = Item.objects.create(name="Rice", group=group, unit=unit, cost_price=50, sale_price=60)
        Stock.objects.create(item=cls.item, warehouse=cls.wh_a, quantity=100)
        Stock.objects.create(item=cls.item, warehouse=cls.wh_b, quantity=100)

        cls.customer = Party.objects.create(name="Karim", type=Party.Type.CUSTOMER)
        cls.supplier = Party.objects.create(name="Acme Supply", type=Party.Type.SUPPLIER)

    def _pre_setup(self):
        # Cached values (e.g. the store profile) must not leak between tests,
        # since each test's database changes are rolled back.
        from django.core.cache import cache

        super()._pre_setup()
        cache.clear()

    def login(self, user):
        self.client.force_login(user)


class RolePermissionTests(BaseERPTest):
    def test_cashier_area_access(self):
        self.login(self.cashier)
        self.assertEqual(self.client.get(reverse("sales:pos")).status_code, 200)
        self.assertEqual(self.client.get(reverse("parties:list")).status_code, 200)
        for name in ["purchase:entry", "accounts:cash_book", "reports:index",
                     "inventory:transfer_entry", "assistant:chat", "assistant:scan_list"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)

    def test_stock_keeper_area_access(self):
        self.login(self.keeper)
        for name in ["purchase:entry", "inventory:transfer_entry", "assistant:reorder", "assistant:scan_list"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        for name in ["sales:pos", "accounts:cash_book", "reports:index", "assistant:chat"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)

    def test_owner_and_manager_see_everything(self):
        for user in (self.owner, self.manager):
            self.login(user)
            for name in ["sales:pos", "purchase:entry", "accounts:cash_book", "reports:index",
                         "inventory:transfer_entry", "assistant:chat", "parties:list"]:
                self.assertEqual(self.client.get(reverse(name)).status_code, 200, (user, name))

    def test_sidebar_hides_forbidden_links(self):
        self.login(self.cashier)
        html = self.client.get(reverse("dashboard")).content.decode()
        self.assertIn(reverse("sales:pos"), html)
        self.assertNotIn(reverse("accounts:cash_book"), html)
        self.assertNotIn(reverse("reports:index"), html)

    def test_cashier_cannot_open_other_warehouse_receipt(self):
        other = SalesInvoice.objects.create(
            invoice_no="SI-X", warehouse=self.wh_b, date="2026-11-30", created_by=self.owner)
        self.login(self.cashier)
        self.assertEqual(self.client.get(reverse("sales:receipt", args=[other.pk])).status_code, 403)

    def test_cash_book_only_shows_accessible_warehouses(self):
        for wh in (self.wh_a, self.wh_b):
            CashBookEntry.objects.create(warehouse=wh, date="2026-11-30", entry_type="IN",
                                         amount=10, description=f"entry-{wh.name}", created_by=self.owner)
        self.manager.assigned_warehouses.add(self.wh_a)
        self.login(self.manager)
        html = self.client.get(reverse("accounts:cash_book"),
                               {"date_from": "2026-11-01", "date_to": "2026-11-30"}).content.decode()
        self.assertIn("entry-Store A", html)
        self.assertNotIn("entry-Store B", html)

    def test_keeper_cannot_transfer_out_of_unassigned_warehouse(self):
        self.login(self.keeper)
        session = self.client.session
        session["transfer_cart"] = {str(self.item.id): {"name": "Rice", "unit": "pc", "quantity": "5", "unit_price": "0"}}
        session.save()
        self.client.post(reverse("inventory:checkout"),
                         {"from_warehouse_id": self.wh_b.id, "to_warehouse_id": self.wh_a.id})
        self.assertEqual(Stock.objects.get(item=self.item, warehouse=self.wh_b).quantity, 100)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class ScanConfirmOnceTests(BaseERPTest):
    def test_second_confirm_does_not_duplicate_purchase(self):
        receipt = ScannedReceipt.objects.create(
            image=SimpleUploadedFile("r.jpg", b"x", content_type="image/jpeg"),
            uploaded_by=self.owner,
            extracted_data={"items": [{"name": "Rice", "quantity": 10, "unit_price": 50}]},
        )
        self.login(self.owner)
        data = {"warehouse_id": self.wh_a.id, "supplier_id": self.supplier.id,
                "item_id": [self.item.id], "quantity": ["10"], "unit_price": ["50"], "paid_amount": "0"}
        url = reverse("assistant:scan_confirm", args=[receipt.pk])
        self.client.post(url, data)
        self.client.post(url, data)

        self.assertEqual(PurchaseInvoice.objects.count(), 1)
        self.assertEqual(Stock.objects.get(item=self.item, warehouse=self.wh_a).quantity, 110)
        receipt.refresh_from_db()
        self.assertEqual(receipt.status, ScannedReceipt.Status.CONVERTED)

    def test_discard_cannot_undo_converted(self):
        receipt = ScannedReceipt.objects.create(
            image=SimpleUploadedFile("r.jpg", b"x", content_type="image/jpeg"),
            uploaded_by=self.owner, status=ScannedReceipt.Status.CONVERTED)
        self.login(self.owner)
        self.client.post(reverse("assistant:scan_discard", args=[receipt.pk]))
        receipt.refresh_from_db()
        self.assertEqual(receipt.status, ScannedReceipt.Status.CONVERTED)


class WalkInSaleTests(BaseERPTest):
    def checkout(self, **post):
        self.login(self.cashier)
        session = self.client.session
        session["pos_warehouse_id"] = self.wh_a.id
        session["sales_cart"] = {str(self.item.id): {"name": "Rice", "unit": "pc", "quantity": "2", "unit_price": "60"}}
        session.save()
        return self.client.post(reverse("sales:checkout"), {"payment_type": "CASH", "discount": "0", **post})

    def test_walk_in_underpaid_is_rejected(self):
        self.checkout(paid_amount="50")
        self.assertEqual(SalesInvoice.objects.count(), 0)
        self.assertEqual(Stock.objects.get(item=self.item, warehouse=self.wh_a).quantity, 100)

    def test_walk_in_overpaid_is_rejected(self):
        self.checkout(paid_amount="500")
        self.assertEqual(SalesInvoice.objects.count(), 0)

    def test_walk_in_fully_paid_succeeds(self):
        self.checkout(paid_amount="120")
        self.assertEqual(SalesInvoice.objects.count(), 1)
        self.assertEqual(CashBookEntry.objects.get().amount, Decimal("120"))

    def test_credit_sale_to_customer_goes_on_ledger(self):
        self.checkout(paid_amount="20", party_id=self.customer.id)
        self.assertEqual(SalesInvoice.objects.count(), 1)
        self.assertEqual(self.customer.get_balance(), Decimal("100"))

    def test_discount_larger_than_subtotal_is_rejected(self):
        self.checkout(paid_amount="0", discount="500", party_id=self.customer.id)
        self.assertEqual(SalesInvoice.objects.count(), 0)


class PartyTransactionTests(BaseERPTest):
    def post(self, **data):
        self.login(self.cashier)
        return self.client.post(reverse("parties:record_transaction", args=[self.customer.pk]),
                                {"warehouse_id": self.wh_a.id, "amount": "100", "mode": "CASH", **data})

    def test_missing_voucher_type_is_rejected_not_500(self):
        response = self.post()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Voucher.objects.count(), 0)
        self.assertEqual(LedgerEntry.objects.count(), 0)

    def test_invalid_mode_is_rejected(self):
        self.post(voucher_type="RECEIPT", mode="BITCOIN")
        self.assertEqual(Voucher.objects.count(), 0)

    def test_receipt_records_voucher_cashbook_and_ledger(self):
        self.post(voucher_type="RECEIPT")
        voucher = Voucher.objects.get()
        self.assertEqual(LedgerEntry.objects.get().reference, f"Voucher-{voucher.pk}")
        self.assertEqual(CashBookEntry.objects.get().amount, Decimal("100"))
        self.assertEqual(self.customer.get_balance(), Decimal("-100"))


@override_settings(STORAGES=TEST_STORAGES, MEDIA_ROOT=tempfile.mkdtemp())
class PageRenderSmokeTests(BaseERPTest):
    """Every page renders (with data, empty, and as error pages) without template errors."""

    def setUp(self):
        self.login(self.owner)
        session = self.client.session
        session["pos_warehouse_id"] = self.wh_a.id
        session["sales_cart"] = {str(self.item.id): {"name": "Rice", "unit": "pc", "quantity": "2", "unit_price": "60"}}
        session.save()
        self.client.post(reverse("sales:checkout"), {"payment_type": "CASH", "discount": "0",
                                                     "paid_amount": "20", "party_id": self.customer.id})
        self.sale = SalesInvoice.objects.get()
        self.receipt = ScannedReceipt.objects.create(
            image=SimpleUploadedFile("r.jpg", b"x", content_type="image/jpeg"), uploaded_by=self.owner,
            extracted_data={"supplier_name": "Acme Supply", "items": [{"name": "Rice", "quantity": 3, "unit_price": 50}]})
        Stock.objects.filter(warehouse=self.wh_b).update(quantity=0)  # something low on stock

    def test_all_pages_render(self):
        urls = [
            reverse("dashboard"), reverse("sales:pos"), reverse("sales:item_search"),
            reverse("sales:receipt", args=[self.sale.pk]), reverse("purchase:entry"), reverse("purchase:item_search"),
            reverse("inventory:transfer_entry"), reverse("inventory:item_search"),
            reverse("parties:list"), reverse("parties:detail", args=[self.customer.pk]),
            reverse("accounts:cash_book"), reverse("reports:index"), reverse("reports:low_stock"),
            reverse("reports:dues"), reverse("reports:daily_sales"), reverse("assistant:chat"),
            reverse("assistant:reorder"), reverse("assistant:scan_list"),
            reverse("assistant:scan_review", args=[self.receipt.pk]),
        ]
        for url in urls:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            self.assertNotIn(b"{%", response.content, url)

    def test_cart_partials_render(self):
        r = self.client.post(reverse("sales:add_to_cart"), {"item_id": self.item.id})
        self.assertContains(r, 'id="cart-totals"')
        self.assertContains(r, 'id="cart-count"')
        r = self.client.post(reverse("purchase:add_to_cart"), {"item_id": self.item.id})
        self.assertContains(r, 'hx-swap-oob="true"')

    def test_login_and_error_pages_render(self):
        purchase = PurchaseInvoice.objects.create(invoice_no="PI-T", warehouse=self.wh_a, supplier=self.supplier,
                                                  date="2026-11-30", created_by=self.owner)
        self.assertEqual(self.client.get(reverse("purchase:detail", args=[purchase.pk])).status_code, 200)
        self.client.logout()
        self.assertContains(self.client.get(reverse("login")), "Welcome back")
        self.login(self.cashier)
        self.assertContains(self.client.get(reverse("reports:index")), "You don't have access", status_code=403)
        self.assertContains(self.client.get("/no-such-page/"), "couldn't find that page", status_code=404)

    def test_empty_dashboard_renders(self):
        SalesInvoice.objects.all().delete()
        self.assertContains(self.client.get(reverse("dashboard")), "No sales yet")


class ChatMarkdownTests(TestCase):
    def test_renders_bold_and_lists_and_escapes_html(self):
        from assistant.templatetags.chat_format import chat_markdown
        html = chat_markdown("Today's sales:\n\n* **Total:** ৳0\n* Invoices: 0\n<script>alert(1)</script>")
        self.assertIn("<ul", html)
        self.assertIn('<strong class="font-semibold text-ink">Total:</strong>', html)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)


class CollectStaticTests(TestCase):
    """Production runs collectstatic with the manifest storage, which rewrites
    every url()/@import in collected CSS and fails on anything unresolvable
    (e.g. a Tailwind source file's `@import "tailwindcss"`)."""

    def test_collectstatic_with_manifest_storage(self):
        from django.core.management import call_command
        with override_settings(STATIC_ROOT=tempfile.mkdtemp()):
            call_command("collectstatic", interactive=False, verbosity=0)


class PerformancePlumbingTests(BaseERPTest):
    def test_icon_tag_renders_inline_svg_and_rejects_unknown_names(self):
        from django.template import Context, Template, TemplateSyntaxError
        html = Template('{% icon "plus" "size-4" id="x" %}').render(Context())
        self.assertIn('<svg', html)
        self.assertIn('class="lucide lucide-plus size-4"', html)
        self.assertIn('id="x"', html)
        with self.assertRaises(TemplateSyntaxError):
            Template('{% icon "no-such-icon" %}').render(Context())

    def test_server_timing_header(self):
        self.login(self.owner)
        response = self.client.get(reverse("dashboard"))
        self.assertRegex(response["Server-Timing"], r'app;dur=[\d.]+.*db;dur=[\d.]+;desc="\d+ queries"')

    def test_no_third_party_or_lucide_js_left(self):
        import glob
        for path in glob.glob("**/templates/**/*.html", recursive=True):
            if path.startswith(("venv", "staticfiles")):
                continue
            content = open(path, encoding="utf-8").read()
            self.assertNotIn("data-lucide", content, path)
            self.assertNotIn("unpkg.com", content, path)
            self.assertNotIn("fonts.googleapis.com", content, path)


class InvoiceNumberingTests(BaseERPTest):
    def _sale(self):
        from sales.services import complete_sale

        class Cart(list):
            subtotal = Decimal("60")
            def clear(self): pass
        return complete_sale(warehouse=self.wh_a, party=None, payment_type="CASH", paid_amount=Decimal("60"),
                             discount=Decimal("0"), cart=Cart([{"item_id": self.item.id, "quantity": Decimal(1), "unit_price": Decimal(60)}]),
                             user=self.owner)

    def test_numbers_keep_increasing_after_an_invoice_is_redated(self):
        first, second = self._sale(), self._sale()
        self.assertTrue(first.invoice_no.endswith("-0001") and second.invoice_no.endswith("-0002"))
        # Re-dating (or deleting) the first used to make the count-based number repeat "-0002".
        SalesInvoice.objects.filter(pk=first.pk).update(date="2020-01-01")
        self.assertTrue(self._sale().invoice_no.endswith("-0003"))


@override_settings(GEMINI_API_KEY="test-key")
class AIResilienceTests(BaseERPTest):
    def _client_raising(self, *failures):
        from unittest import mock
        calls = []

        def generate_content(model, **kwargs):
            calls.append(model)
            outcome = failures[len(calls) - 1]
            if isinstance(outcome, Exception):
                raise outcome
            return mock.Mock(text=outcome)
        client = mock.Mock()
        client.models.generate_content.side_effect = generate_content
        return mock.patch("assistant.services._client", return_value=client), calls

    def _overloaded(self):
        from google.genai import errors
        return errors.ServerError(503, {"error": {"code": 503, "message": "high demand", "status": "UNAVAILABLE"}})

    def test_falls_back_to_second_model_when_primary_overloaded(self):
        from assistant import services
        patcher, calls = self._client_raising(self._overloaded(), "Fine answer")
        with patcher:
            record = services.ask_business_question("Sales today?", self.owner)
        self.assertEqual(record.answer, "Fine answer")
        self.assertEqual(calls, [services.MODEL_NAME, services.FALLBACK_MODELS[0]])

    def test_friendly_error_when_every_model_is_down(self):
        from assistant import services
        patcher, _ = self._client_raising(self._overloaded(), self._overloaded())
        with patcher:
            record = services.ask_business_question("Sales today?", self.owner)
        self.assertIn("busy or not responding", record.error)

    def test_client_has_timeout_and_bounded_retries(self):
        from assistant import services
        opts = services._client()._api_client._http_options
        self.assertEqual(opts.timeout, services.REQUEST_TIMEOUT_MS)
        self.assertEqual(opts.retry_options.attempts, 1)


class PolishTests(BaseERPTest):
    def test_bad_dates_in_query_fall_back_instead_of_500(self):
        self.login(self.manager)
        self.assertEqual(self.client.get(reverse("reports:daily_sales"), {"date": "not-a-date"}).status_code, 200)
        resp = self.client.get(reverse("accounts:cash_book"), {"date_from": "2026-13-40", "date_to": "x"})
        self.assertEqual(resp.status_code, 200)

    def test_receipt_upload_rejects_non_images(self):
        self.login(self.manager)
        fake = SimpleUploadedFile("receipt.jpg", b"%PDF-1.4 not an image", content_type="image/jpeg")
        resp = self.client.post(reverse("assistant:scan_upload"), {"image": fake}, follow=True)
        self.assertContains(resp, "isn&#x27;t a readable image")
        self.assertFalse(ScannedReceipt.objects.exists())

    def test_pos_pages_have_skeletons_and_mobile_cart_bar(self):
        for user, name in [(self.cashier, "sales:pos"), (self.keeper, "purchase:entry"),
                           (self.keeper, "inventory:transfer_entry")]:
            self.login(user)
            html = self.client.get(reverse(name)).content.decode()
            self.assertIn('id="mobile-cart-bar"', html, name)
            self.assertIn('class="skeleton-tile"', html, name)
            self.assertIn('id="cart-panel"', html, name)

    def test_receipt_has_thermal_and_a4_print(self):
        WalkInSaleTests.checkout(self, paid_amount="120")
        invoice = SalesInvoice.objects.get()
        html = self.client.get(reverse("sales:receipt", args=[invoice.pk])).content.decode()
        self.assertIn('data-print="thermal"', html)
        self.assertIn('class="thermal-slip"', html)

    def test_admin_uses_app_branding(self):
        admin = User.objects.create_superuser("root", password="pw")
        self.login(admin)
        html = self.client.get("/admin/").content.decode()
        self.assertIn("css/admin.css", html)
        self.assertIn("Back to app", html)


class FeatureTestBase(BaseERPTest):
    def sell(self, qty="2", paid="120", party=None, discount="0", user=None):
        """Sell `qty` Rice (60 each, cost 50) from Store A through the real checkout."""
        self.login(user or self.manager)
        session = self.client.session
        session["pos_warehouse_id"] = self.wh_a.id
        session["sales_cart"] = {str(self.item.id): {"name": "Rice", "unit": "pc", "quantity": qty, "unit_price": "60"}}
        session.save()
        post = {"payment_type": "CASH", "discount": discount, "paid_amount": paid}
        if party:
            post["party_id"] = party.id
        self.client.post(reverse("sales:checkout"), post)
        return SalesInvoice.objects.order_by("-id").first()

    def stock_a(self):
        return Stock.objects.get(item=self.item, warehouse=self.wh_a).quantity


class SalesReturnTests(FeatureTestBase):
    def return_items(self, invoice, qty, refund_mode="CASH"):
        line = invoice.items.get()
        return self.client.post(reverse("sales:return_create", args=[invoice.pk]),
                                {f"qty_{line.id}": qty, "refund_mode": refund_mode, "reason": "Damaged"})

    def test_sale_records_cost_at_time_of_sale(self):
        invoice = self.sell()
        self.assertEqual(invoice.items.get().unit_cost, Decimal("50"))

    def test_partial_then_full_return_restores_stock_and_refunds_cash(self):
        from sales.models import SalesReturn
        invoice = self.sell(qty="2", paid="120")
        self.assertEqual(self.stock_a(), 98)
        self.return_items(invoice, "1")
        self.assertEqual(self.stock_a(), 99)
        r = SalesReturn.objects.get()
        self.assertEqual(r.total, Decimal("60"))
        refund = CashBookEntry.objects.get(reference=r.return_no)
        self.assertEqual((refund.entry_type, refund.amount), ("OUT", Decimal("60")))
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.CONFIRMED)

        self.return_items(invoice, "1")
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SalesInvoice.Status.CANCELLED)
        self.assertEqual(self.stock_a(), 100)

    def test_cannot_return_more_than_sold(self):
        from sales.models import SalesReturn
        invoice = self.sell(qty="2", paid="120")
        self.return_items(invoice, "3")
        self.assertFalse(SalesReturn.objects.exists())
        self.assertEqual(self.stock_a(), 98)

    def test_khata_return_reduces_customer_due(self):
        invoice = self.sell(qty="2", paid="0", party=self.customer)
        self.assertEqual(self.customer.get_balance(), Decimal("120"))
        self.return_items(invoice, "1", refund_mode="KHATA")
        self.assertEqual(self.customer.get_balance(), Decimal("60"))
        self.assertFalse(CashBookEntry.objects.filter(entry_type="OUT").exists())

    def test_return_refunds_discounted_price(self):
        from sales.models import SalesReturn
        invoice = self.sell(qty="2", paid="100", discount="20")  # 120 - 20 = 100
        self.return_items(invoice, "1")
        self.assertEqual(SalesReturn.objects.get().total, Decimal("50.00"))

    def test_walk_in_cannot_use_khata(self):
        from sales.models import SalesReturn
        invoice = self.sell()
        self.return_items(invoice, "1", refund_mode="KHATA")
        self.assertFalse(SalesReturn.objects.exists())

    def test_cashier_cannot_take_returns(self):
        invoice = self.sell(user=self.cashier)
        self.assertEqual(self.client.get(reverse("sales:return_create", args=[invoice.pk])).status_code, 403)
        self.assertNotContains(self.client.get(reverse("sales:receipt", args=[invoice.pk])), "/return/")

    def test_invoice_list_and_receipt_show_returns(self):
        invoice = self.sell()
        self.return_items(invoice, "1")
        self.assertContains(self.client.get(reverse("sales:invoice_list"), {"q": invoice.invoice_no}), invoice.invoice_no)
        self.assertContains(self.client.get(reverse("sales:receipt", args=[invoice.pk])), "Partly returned")

    def test_dashboard_sales_are_net_of_returns(self):
        invoice = self.sell(qty="2", paid="120")
        self.return_items(invoice, "1")
        self.assertEqual(self.client.get(reverse("dashboard")).context["todays_sales"], Decimal("60"))


class ItemAndStockTests(FeatureTestBase):
    def test_create_item_with_new_group_unit_and_opening_stock(self):
        from inventory.models import StockAdjustment
        self.login(self.keeper)
        resp = self.client.post(reverse("inventory:item_create"), {
            "name": "Sugar 1kg", "code": "SUG1", "new_group": "Grocery", "new_unit": "pkt",
            "cost_price": "100", "sale_price": "120", "reorder_level": "5", "is_active": "on",
            "opening_stock": "25", "opening_warehouse": self.wh_a.id,
        })
        self.assertEqual(resp.status_code, 302)
        sugar = Item.objects.get(code="SUG1")
        self.assertEqual((sugar.group.name, sugar.unit.short_name), ("Grocery", "pkt"))
        self.assertEqual(Stock.objects.get(item=sugar, warehouse=self.wh_a).quantity, 25)
        self.assertEqual(StockAdjustment.objects.get().reason, "OPENING")

    def test_duplicate_code_rejected(self):
        self.item.code = "RICE5"
        self.item.save()
        self.login(self.manager)
        resp = self.client.post(reverse("inventory:item_create"), {
            "name": "Other", "code": "rice5", "group": self.item.group_id, "unit": self.item.unit_id,
            "cost_price": "1", "sale_price": "2", "reorder_level": "0",
        })
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "already uses this code")

    def test_edit_item_and_list_page(self):
        self.login(self.manager)
        self.client.post(reverse("inventory:item_edit", args=[self.item.pk]), {
            "name": "Rice 5kg", "code": "", "group": self.item.group_id, "unit": self.item.unit_id,
            "cost_price": "50", "sale_price": "65", "reorder_level": "10", "is_active": "on",
        })
        self.item.refresh_from_db()
        self.assertEqual((self.item.name, self.item.sale_price), ("Rice 5kg", Decimal("65")))
        self.assertContains(self.client.get(reverse("inventory:item_list")), "Rice 5kg")

    def test_cashier_cannot_manage_items(self):
        self.login(self.cashier)
        self.assertEqual(self.client.get(reverse("inventory:item_list")).status_code, 403)

    def test_stock_adjustment_sets_quantity_and_records_loss(self):
        from inventory.models import StockAdjustment
        self.login(self.keeper)
        self.client.post(reverse("inventory:adjustments"), {
            "warehouse": self.wh_a.id, "item": self.item.id, "counted_quantity": "95", "reason": "DAMAGED", "note": "rats",
        })
        self.assertEqual(self.stock_a(), 95)
        adj = StockAdjustment.objects.get()
        self.assertEqual((adj.change, adj.value_change), (Decimal("-5"), Decimal("-250")))

    def test_keeper_cannot_adjust_other_warehouse(self):
        self.login(self.keeper)  # assigned to Store A only
        self.client.post(reverse("inventory:adjustments"), {
            "warehouse": self.wh_b.id, "item": self.item.id, "counted_quantity": "1", "reason": "LOST",
        })
        self.assertEqual(Stock.objects.get(item=self.item, warehouse=self.wh_b).quantity, 100)


class BarcodeScanTests(FeatureTestBase):
    def setUp(self):
        self.item.code = "8901234567890"
        self.item.save()

    def test_scan_adds_item_by_exact_code(self):
        self.login(self.cashier)
        resp = self.client.post(reverse("sales:scan_add"), {"code": " 8901234567890 "})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("erp:scanned", resp["HX-Trigger"])
        self.assertIn(str(self.item.id), self.client.session["sales_cart"])

    def test_unknown_code_shows_error_and_changes_nothing(self):
        self.login(self.cashier)
        resp = self.client.post(reverse("sales:scan_add"), {"code": "000"})
        self.assertEqual(resp.status_code, 204)
        self.assertIn("No item with code", resp["HX-Trigger"])
        self.assertFalse(self.client.session.get("sales_cart"))

    def test_scan_on_purchase_and_transfer(self):
        self.login(self.keeper)
        self.assertEqual(self.client.post(reverse("purchase:scan_add"), {"code": "8901234567890"}).status_code, 200)
        self.assertEqual(self.client.post(reverse("inventory:scan_add"), {"code": "8901234567890"}).status_code, 200)


class ProfitAndExportTests(FeatureTestBase):
    def test_profit_report_figures(self):
        from inventory.services import adjust_stock
        invoice = self.sell(qty="3", paid="180")  # revenue 180, cost 150
        line = invoice.items.get()
        self.client.post(reverse("sales:return_create", args=[invoice.pk]),
                         {f"qty_{line.id}": "1", "refund_mode": "CASH"})  # -60 revenue, -50 cost
        CashBookEntry.objects.create(warehouse=self.wh_a, date=invoice.date, entry_type="OUT", amount=30,
                                     category="Electricity", created_by=self.manager)
        adjust_stock(warehouse=self.wh_a, item=self.item, new_quantity=self.stock_a() - 1,
                     reason="DAMAGED", user=self.manager)  # -50
        ctx = self.client.get(reverse("reports:profit")).context
        self.assertEqual(ctx["revenue"], Decimal("120"))
        self.assertEqual(ctx["cogs"], Decimal("100"))
        self.assertEqual(ctx["gross_profit"], Decimal("20"))
        self.assertEqual(ctx["expenses"], Decimal("30"))
        self.assertEqual(ctx["stock_change"], Decimal("-50"))
        self.assertEqual(ctx["net_profit"], Decimal("-60"))

    def test_excel_exports(self):
        self.sell()
        self.login(self.owner)
        for name in ["reports:profit", "reports:daily_sales", "reports:low_stock", "reports:dues",
                     "accounts:cash_book", "sales:invoice_list", "inventory:item_list", "inventory:adjustments"]:
            resp = self.client.get(reverse(name), {"export": "xlsx"})
            self.assertEqual(resp.status_code, 200, name)
            self.assertEqual(resp["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", name)
            self.assertTrue(resp.content.startswith(b"PK"), name)  # xlsx is a zip

    def test_new_pages_render(self):
        self.login(self.owner)
        for name in ["reports:profit", "reports:index", "sales:invoice_list", "inventory:item_list",
                     "inventory:item_create", "inventory:adjustments"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)


class UxPolishTests(BaseERPTest):
    def test_getting_started_shows_until_setup_done(self):
        self.login(self.manager)
        self.assertContains(self.client.get(reverse("dashboard")), "Getting started")  # no sale yet
        self.assertEqual(self.client.get(reverse("dashboard")).context["setup"]["done_count"], 2)

    def test_cashier_sees_checklist_because_they_manage_parties(self):
        self.login(self.cashier)
        self.assertContains(self.client.get(reverse("dashboard")), "Getting started")  # parties area

    def test_shortcuts_dialog_and_hints(self):
        self.login(self.cashier)
        html = self.client.get(reverse("sales:pos")).content.decode()
        self.assertIn('id="shortcuts-dialog"', html)
        self.assertIn('class="kbd-hint">F9', html)
        self.assertIn('data-s="/sales/"', html)
        self.assertNotIn('data-r=', html)  # cashier can't open reports


class StoreReadinessTests(FeatureTestBase):
    def buy(self, qty, cost, discount="0"):
        self.login(self.keeper)
        session = self.client.session
        session["purchase_warehouse_id"] = self.wh_a.id
        session["purchase_cart"] = {str(self.item.id): {"name": "Rice", "unit": "pc", "quantity": qty, "unit_price": cost}}
        session.save()
        self.client.post(reverse("purchase:checkout"), {
            "supplier_id": self.supplier.id, "paid_amount": "0", "discount": discount, "payment_mode": "CASH",
        })
        self.item.refresh_from_db()

    def test_purchase_moves_cost_to_weighted_average(self):
        # 200 on hand (100 + 100) at 50; buy 200 at 80 -> (200*50 + 200*80) / 400 = 65
        self.buy("200", "80")
        self.assertEqual(self.item.cost_price, Decimal("65.00"))

    def test_purchase_discount_lowers_cost(self):
        # 200 at 50 on hand; buy 200 at 80 with 20% off (3200 of 16000) -> unit 64 -> avg 57
        self.buy("200", "80", discount="3200")
        self.assertEqual(self.item.cost_price, Decimal("57.00"))

    def test_store_settings_owner_only_and_on_receipt(self):
        self.login(self.manager)
        self.assertEqual(self.client.get(reverse("store_settings")).status_code, 403)
        self.login(self.owner)
        self.client.post(reverse("store_settings"), {
            "name": "Karim Supershop", "address": "Mirpur 10, Dhaka", "phone": "01700000000",
            "receipt_footer": "Come again!",
        })
        invoice = self.sell()
        html = self.client.get(reverse("sales:receipt", args=[invoice.pk])).content.decode()
        for text in ["Karim Supershop", "Mirpur 10, Dhaka", "01700000000", "Come again!"]:
            self.assertIn(text, html)
        self.assertIn("<title>Dashboard · Karim Supershop</title>", self.client.get(reverse("dashboard")).content.decode())


class ItemImportTests(FeatureTestBase):
    def sheet(self, rows, headers=None):
        from io import BytesIO

        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.append(headers or ["Name", "Code / barcode", "Group", "Unit", "Cost price", "Sale price", "Reorder at", "Opening stock"])
        for r in rows:
            ws.append(r)
        buf = BytesIO()
        wb.save(buf)
        buf.seek(0)
        buf.name = "items.xlsx"
        return buf

    def upload(self, buf):
        self.login(self.keeper)
        return self.client.post(reverse("inventory:item_import"), {"file": buf, "warehouse": self.wh_a.id}, follow=True)

    def test_template_download(self):
        self.login(self.keeper)
        resp = self.client.get(reverse("inventory:item_import"), {"template": 1})
        self.assertTrue(resp.content.startswith(b"PK"))

    def test_import_creates_and_updates(self):
        self.item.code = "RICE5"
        self.item.save()
        resp = self.upload(self.sheet([
            ["Rice 5kg", "RICE5", "General", "pc", 52, 62, 10, 999],      # existing -> updated, stock untouched
            ["Sugar 1kg", 8941000000017, "Grocery", "kg", 100, 120, 5, 30],  # new, numeric barcode
        ]))
        self.assertContains(resp, "1 new item, 1 updated")
        self.item.refresh_from_db()
        self.assertEqual((self.item.name, self.item.sale_price), ("Rice 5kg", Decimal("62")))
        self.assertEqual(self.stock_a(), 100)
        sugar = Item.objects.get(code="8941000000017")
        self.assertEqual(Stock.objects.get(item=sugar, warehouse=self.wh_a).quantity, 30)

    def test_bad_rows_import_nothing(self):
        resp = self.upload(self.sheet([
            ["Good item", "", "G", "pc", 1, 2, 0, 0],
            ["", "", "G", "pc", 1, 2, 0, 0],
            ["Bad price", "", "G", "pc", 1, "abc", 0, 0],
        ]))
        self.assertContains(resp, "Nothing was imported")
        self.assertContains(resp, "Row 3: Name is missing")
        self.assertContains(resp, "isn&#x27;t a number")
        self.assertFalse(Item.objects.filter(name="Good item").exists())

    def test_not_an_excel_file(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        resp = self.upload(SimpleUploadedFile("items.xlsx", b"not a workbook"))
        self.assertContains(resp, "isn&#x27;t an Excel")


class StoreProfileCacheTests(BaseERPTest):
    def test_login_page_needs_no_query_once_cached(self):
        self.client.get(reverse("login"))
        with self.assertNumQueries(0):
            self.client.get(reverse("login"))

    def test_saving_refreshes_cached_name(self):
        from core.models import StoreProfile
        StoreProfile.load()
        profile = StoreProfile.load()
        profile.name = "New Name"
        profile.save()
        self.assertEqual(StoreProfile.load().name, "New Name")
