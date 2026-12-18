import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CustomerManagementSecurityTests(unittest.TestCase):
    def test_password_hashing_and_server_side_verification_are_used(self):
        module = (ROOT / "account_management.py").read_text(encoding="utf-8")
        self.assertIn("bcrypt.hashpw", module)
        self.assertIn("bcrypt.checkpw", module)
        self.assertNotIn('"password": values["password"]', module)
        self.assertIn('"password_hash": _hash_password(values["password"])', module)

    def test_subscription_access_fails_closed_for_managed_customers(self):
        module = (ROOT / "account_management.py").read_text(encoding="utf-8")
        self.assertIn("Access check unavailable", module)
        self.assertIn('"allowed": False', module)
        self.assertIn('"Suspended"', module)
        self.assertIn('"Expired"', module)

    def test_payment_record_does_not_extend_subscription(self):
        module = (ROOT / "account_management.py").read_text(encoding="utf-8")
        start = module.index("def record_payment")
        end = module.index("def get_management_data")
        payment_function = module[start:end]
        self.assertNotIn('"expiry_date"', payment_function)
        self.assertNotIn('"start_date"', payment_function)

    def test_csv_and_ui_never_select_or_export_password_hash(self):
        module = (ROOT / "account_management.py").read_text(encoding="utf-8")
        self.assertIn('"password_hash"', module)
        self.assertIn('"Export customer records (CSV)"', module)
        self.assertIn('"Export payment history (CSV)"', module)
        self.assertNotIn('select("*")', module[module.index("def get_management_data"):])

    def test_supabase_tables_are_rls_protected_and_client_access_revoked(self):
        sql = (ROOT / "supabase" / "customer_management.sql").read_text(encoding="utf-8").lower()
        for table in ("academy_accounts", "academy_subscriptions", "academy_payments", "academy_admin_audit"):
            self.assertIn(f"alter table public.{table} enable row level security", sql)
            self.assertIn(f"revoke all on public.{table} from anon, authenticated", sql)

    def test_admin_dashboard_permission_and_no_registration(self):
        app = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertIn('if st.session_state.get("active_role") != "admin":', (ROOT / "account_management.py").read_text(encoding="utf-8"))
        self.assertNotIn("Create account", app)
        self.assertIn("Customer & Subscription Management", (ROOT / "account_management.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
