"""Secure, server-side account and manual subscription management.

All database access uses the Supabase service-role key on the Streamlit server.
Passwords are stored only as bcrypt hashes. Never return hashes to UI/export.
"""
from __future__ import annotations

import bcrypt
import re
from datetime import date, datetime, timezone, timedelta

import streamlit as st
from supabase import create_client

ADMIN_USERNAME = "Admin"
LIVE_COURSES = ("Canadian French",)
STATUSES = ("Active", "Pending Payment", "Expiring Soon", "Expired", "Suspended", "Cancelled")


@st.cache_resource(show_spinner=False)
def _cached_client(url: str, key: str):
    return create_client(url, key)


def _client():
    try:
        settings = st.secrets["supabase"]
        return _cached_client(str(settings["url"]), str(settings["service_role_key"]))
    except Exception:
        return None


def database_ready() -> bool:
    return _client() is not None


def _now():
    return datetime.now(timezone.utc)


def _hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("ascii")


def _verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("ascii"))
    except (ValueError, TypeError):
        return False


def _require_admin(actor: str) -> bool:
    """Re-check administrator role in the database before every privileged mutation."""
    client = _client()
    if client is None:
        return False
    try:
        row = client.table("academy_accounts").select("role,is_active").eq(
            "username", actor
        ).single().execute().data
        return bool(row and row.get("role") == "admin" and row.get("is_active"))
    except Exception:
        return False


def _audit(actor: str, customer_id, action: str, details=None):
    client = _client()
    if client is None:
        return
    try:
        client.table("academy_admin_audit").insert({
            "actor_username": actor, "customer_id": customer_id,
            "action": action, "details": details or {},
        }).execute()
    except Exception:
        pass


def _migrate_legacy_accounts(legacy_users):
    """Import pre-existing Secrets learners as pending customer records.

    Admin and Parth Sharma remain internal accounts. Other legacy learners are
    provisioned as pending customers so the administrator must set their dates
    and confirm access before they can continue learning.
    """
    client = _client()
    if client is None:
        return
    for legacy_name, legacy_password in (legacy_users or {}).items():
        username = str(legacy_name).strip()
        if not username or username.casefold() == ADMIN_USERNAME.casefold():
            continue
        try:
            exists = client.table("academy_accounts").select("id").eq(
                "username", username
            ).limit(1).execute().data
            if exists:
                continue
            internal = username == "Parth Sharma"
            account_type = "internal" if internal else "customer"
            client.table("academy_accounts").insert({
                "username": username, "full_name": username,
                "password_hash": _hash_password(str(legacy_password)),
                "role": "learner", "account_type": account_type, "is_active": True,
            }).execute()
            if not internal:
                account = client.table("academy_accounts").select("id").eq(
                    "username", username
                ).single().execute().data
                today = date.today().isoformat()
                client.table("academy_subscriptions").insert({
                    "customer_id": account["id"], "plan": "Custom",
                    "start_date": today, "expiry_date": today,
                    "amount_paid": 0, "payment_status": "Pending",
                    "payment_method": "Other", "transaction_reference": "",
                    "course_access": ["Canadian French"],
                    "account_status": "Pending Payment",
                    "admin_notes": "Migrated legacy account. Administrator must set payment and membership dates before access.",
                }).execute()
        except Exception:
            # Keep migration idempotent and let an administrator repair a
            # partially migrated account from the customer management page.
            continue


def authenticate(username: str, password: str, legacy_users=None):
    """Authenticate DB accounts; migrate a legacy Secrets account on first login."""
    username = (username or "").strip()
    if not username or not password:
        return None
    client = _client()
    if client is not None:
        try:
            result = client.table("academy_accounts").select(
                "id,username,full_name,role,account_type,is_active,password_hash"
            ).eq("username", username).limit(1).execute()
            row = result.data[0] if result.data else None
            if row:
                if not row.get("is_active") or not _verify_password(password, row["password_hash"]):
                    return None
                if row.get("role") == "admin":
                    _migrate_legacy_accounts(legacy_users)
                return {k: row[k] for k in ("id", "username", "full_name", "role", "account_type")}
        except Exception:
            return None
        # One-time migration of existing [users] Secrets accounts. Password is
        # immediately hashed; the plaintext is never written to Supabase.
        legacy_users = legacy_users or {}
        expected = legacy_users.get(username)
        if expected is not None:
            import hmac
            if not hmac.compare_digest(str(expected), password):
                return None
            is_admin = username.casefold() == ADMIN_USERNAME.casefold()
            account_type = "internal" if is_admin or username == "Parth Sharma" else "customer"
            try:
                payload = {
                    "username": username, "full_name": username,
                    "password_hash": _hash_password(password),
                    "role": "admin" if is_admin else "learner",
                    "account_type": account_type, "is_active": True,
                }
                client.table("academy_accounts").insert(payload).execute()
                row = client.table("academy_accounts").select(
                    "id,username,full_name,role,account_type"
                ).eq("username", username).single().execute().data
                if account_type == "customer":
                    today = date.today().isoformat()
                    client.table("academy_subscriptions").insert({
                        "customer_id": row["id"], "plan": "Custom",
                        "start_date": today, "expiry_date": today,
                        "amount_paid": 0, "payment_status": "Pending",
                        "payment_method": "Other", "transaction_reference": "",
                        "course_access": ["Canadian French"],
                        "account_status": "Pending Payment",
                        "admin_notes": "Migrated legacy account. Administrator must set payment and membership dates before access.",
                    }).execute()
                if is_admin:
                    _migrate_legacy_accounts(legacy_users)
                return row
            except Exception:
                # Concurrent first login may have inserted the same account.
                try:
                    row = client.table("academy_accounts").select(
                        "id,username,full_name,role,account_type,password_hash"
                    ).eq("username", username).single().execute().data
                    if row and row.get("is_active") and _verify_password(password, row["password_hash"]):
                        return {k: row[k] for k in ("id", "username", "full_name", "role", "account_type")}
                except Exception:
                    pass
                return None
        return None
    # Temporary compatibility before the customer-management migration is run.
    # No new accounts can be created until Supabase is configured.
    legacy_users = legacy_users or {}
    expected = legacy_users.get(username)
    if expected is not None:
        import hmac
        if hmac.compare_digest(str(expected), password):
            is_admin = username.casefold() == ADMIN_USERNAME.casefold()
            return {"id": None, "username": username, "full_name": username,
                    "role": "admin" if is_admin else "learner",
                    "account_type": "internal" if is_admin or username == "Parth Sharma" else "legacy"}
    return None


def get_account_access(username: str):
    """Return the authoritative membership decision for every learner request."""
    client = _client()
    if client is None:
        legacy_courses = ("Canadian French", "Angolan Portuguese") if username == "Parth Sharma" else LIVE_COURSES
        return {"allowed": True, "status": "Legacy mode", "expiry_date": None,
                "course_access": list(legacy_courses), "account_type": "legacy"}
    try:
        account = client.table("academy_accounts").select(
            "id,role,account_type,is_active"
        ).eq("username", username).single().execute().data
        if account.get("role") == "admin":
            return {"allowed": True, "status": "Administrator", "expiry_date": None,
                    "course_access": [], "account_type": account.get("account_type")}
        if not account.get("is_active"):
            return {"allowed": False, "status": "Suspended", "expiry_date": None,
                    "course_access": [], "account_type": account.get("account_type")}
        if account.get("account_type") == "internal":
            legacy_courses = ("Canadian French", "Angolan Portuguese") if username == "Parth Sharma" else LIVE_COURSES
            return {"allowed": True, "status": "Active", "expiry_date": None,
                    "course_access": list(legacy_courses), "account_type": account.get("account_type")}
        sub_result = client.table("academy_subscriptions").select(
            "course_access,start_date,expiry_date,account_status"
        ).eq("customer_id", account["id"]).limit(1).execute()
        sub = sub_result.data[0] if sub_result.data else None
        if not sub:
            return {"allowed": False, "status": "Pending Payment", "expiry_date": None,
                    "course_access": [], "account_type": "customer"}
        status = sub["account_status"]
        expiry = date.fromisoformat(sub["expiry_date"]) if sub.get("expiry_date") else None
        today = date.today()
        start = date.fromisoformat(sub["start_date"]) if sub.get("start_date") else None
        if status in ("Suspended", "Cancelled", "Pending Payment"):
            return {"allowed": False, "status": status, "expiry_date": expiry,
                    "course_access": [], "account_type": "customer"}
        if start and today < start:
            return {"allowed": False, "status": "Pending Payment", "expiry_date": expiry,
                    "course_access": [], "account_type": "customer"}
        if expiry and expiry < today:
            return {"allowed": False, "status": "Expired", "expiry_date": expiry,
                    "course_access": [], "account_type": "customer"}
        if expiry and expiry <= today + timedelta(days=7):
            status = "Expiring Soon"
        return {"allowed": True, "status": status, "expiry_date": expiry,
                "course_access": sub.get("course_access") or [], "account_type": "customer"}
    except Exception:
        # Fail closed for managed customer accounts if the membership lookup fails.
        return {"allowed": False, "status": "Access check unavailable", "expiry_date": None,
                "course_access": [], "account_type": "customer"}


def _account_rows():
    client = _client()
    if client is None:
        return []
    return client.table("academy_accounts").select(
        "id,username,full_name,country,created_at,role,account_type,is_active,is_special_client"
    ).eq("account_type", "customer").order("created_at", desc=True).limit(5000).execute().data or []


def _subscription_map():
    client = _client()
    rows = client.table("academy_subscriptions").select("*").limit(5000).execute().data or []
    return {r["customer_id"]: r for r in rows}


def create_customer(actor: str, values: dict):
    if not _require_admin(actor):
        return False, "Administrator permission is required."
    client = _client()
    username = values["username"].strip()
    if client is None:
        return False, "Supabase is not configured."
    if username.casefold() == ADMIN_USERNAME.casefold():
        return False, "That username is reserved."
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", username):
        return False, "Use a username with 3–32 letters, numbers, dots, underscores or hyphens."
    if len(values["password"]) < 10 or len(values["password"].encode("utf-8")) > 72:
        return False, "Use a password with at least 10 characters and no more than 72 UTF-8 bytes."
    if not values.get("course_access"):
        return False, "Select at least one course."
    if values["expiry_date"] < values["start_date"]:
        return False, "Expiry date cannot be before the subscription start date."
    if (not values.get("is_special_client") and values["payment_status"] == "Received"
            and float(values["amount_paid"]) <= 0):
        return False, "Enter the confirmed amount received, or mark payment as pending."
    created_customer_id = None
    try:
        client.table("academy_accounts").insert({
            "username": username, "full_name": values["full_name"].strip(),
            "password_hash": _hash_password(values["password"]),
            "role": "learner", "account_type": "customer",
            "country": values["country"], "is_active": True,
            "is_special_client": bool(values.get("is_special_client", False)),
        }).execute()
        account = client.table("academy_accounts").select("id").eq(
            "username", username
        ).single().execute().data
        created_customer_id = account["id"]
        client.table("academy_subscriptions").insert({
            "customer_id": account["id"], "plan": values["plan"],
            "start_date": values["start_date"].isoformat(),
            "expiry_date": values["expiry_date"].isoformat(),
            "amount_paid": float(values["amount_paid"]),
            "payment_status": "Pending" if values.get("is_special_client") else values["payment_status"],
            "payment_method": values["payment_method"],
            "transaction_reference": values["transaction_reference"].strip(),
            "course_access": values["course_access"],
            "account_status": "Active" if values.get("is_special_client") or values["payment_status"] == "Received" else "Pending Payment",
            "admin_notes": values["admin_notes"].strip(),
        }).execute()
        if (not values.get("is_special_client") and values["payment_status"] == "Received"
                and float(values["amount_paid"]) > 0):
            client.table("academy_payments").insert({
                "customer_id": account["id"], "amount": float(values["amount_paid"]),
                "paid_on": date.today().isoformat(), "payment_method": values["payment_method"],
                "transaction_reference": values["transaction_reference"].strip(),
                "notes": "Initial payment recorded during account creation.",
                "confirmed_by": actor,
            }).execute()
        _audit(actor, account["id"], "account_created", {
            "username": username, "plan": values["plan"],
            "expiry_date": values["expiry_date"].isoformat(),
        })
        return True, "Customer account created. Share the username and password privately; the password cannot be retrieved later."
    except Exception as exc:
        # Roll back only the account created by this request. Never delete a
        # pre-existing account when the initial username insert hits a duplicate.
        if created_customer_id:
            try:
                client.table("academy_payments").delete().eq("customer_id", created_customer_id).execute()
                client.table("academy_subscriptions").delete().eq("customer_id", created_customer_id).execute()
                client.table("academy_accounts").delete().eq("id", created_customer_id).execute()
            except Exception:
                pass
        message = str(exc).lower()
        if "duplicate" in message or "unique" in message:
            return False, "That username already exists."
        return False, "Could not create the account. Check the database migration and required fields."


def update_customer(actor: str, customer_id: str, account_values: dict, subscription_values: dict):
    if not _require_admin(actor):
        return False
    client = _client()
    if client is None:
        return False
    try:
        existing = client.table("academy_accounts").select("username").eq("id", customer_id).single().execute().data
        old_username = existing["username"]
        new_username = account_values["username"].strip()
        if (not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", new_username)
                or not subscription_values.get("course_access")
                or subscription_values["expiry_date"] < subscription_values["start_date"]):
            return False
        client.table("academy_accounts").update({
            "full_name": account_values["full_name"].strip(),
            "username": new_username,
            "country": account_values["country"],
            "is_special_client": bool(account_values.get("is_special_client", False)),
        }).eq("id", customer_id).execute()
        if old_username != new_username:
            # Progress and activity are username-keyed in the existing app.
            # Move those records with the account rename and invalidate old sessions.
            client.table("learner_progress").update({"username": new_username}).eq("username", old_username).execute()
            client.table("learner_sessions").update({
                "username": new_username, "status": "logged_out", "logout_at": _now().isoformat()
            }).eq("username", old_username).eq("status", "active").is_("logout_at", "null").execute()
            client.table("learner_activity_events").update({"username": new_username}).eq("username", old_username).execute()
        existing_subscription = client.table("academy_subscriptions").select(
            "payment_status,account_status"
        ).eq("customer_id", customer_id).limit(1).execute().data
        previous_subscription = existing_subscription[0] if existing_subscription else {}
        client.table("academy_subscriptions").upsert({
            "customer_id": customer_id,
            "payment_status": previous_subscription.get("payment_status", "Pending"),
            "account_status": previous_subscription.get("account_status", "Pending Payment"),
            "plan": subscription_values["plan"],
            "start_date": subscription_values["start_date"].isoformat(),
            "expiry_date": subscription_values["expiry_date"].isoformat(),
            "amount_paid": float(subscription_values["amount_paid"]),
            "payment_method": subscription_values["payment_method"],
            "transaction_reference": subscription_values["transaction_reference"].strip(),
            "course_access": subscription_values["course_access"],
            "admin_notes": subscription_values["admin_notes"].strip(),
        }, on_conflict="customer_id").execute()
        _audit(actor, customer_id, "account_edited", {
            "username": account_values["username"].strip(),
            "expiry_date": subscription_values["expiry_date"].isoformat(),
        })
        return True
    except Exception:
        return False


def reset_customer_password(actor: str, customer_id: str, new_password: str):
    if (not _require_admin(actor) or len(new_password) < 10
            or len(new_password.encode("utf-8")) > 72):
        return False
    client = _client()
    if client is None:
        return False
    try:
        client.table("academy_accounts").update({
            "password_hash": _hash_password(new_password)
        }).eq("id", customer_id).execute()
        _audit(actor, customer_id, "password_reset", {})
        return True
    except Exception:
        return False


def manage_subscription(actor: str, customer_id: str, action: str, new_expiry=None, new_plan=None):
    if not _require_admin(actor):
        return False
    client = _client()
    if client is None:
        return False
    actions = {
        "Activate subscription": "Active", "Suspend account": "Suspended",
        "Reactivate account": "Active", "Cancel subscription": "Cancelled",
        "Expire subscription": "Expired", "Mark payment as pending": "Pending Payment",
    }
    try:
        update = {}
        if action in actions:
            update["account_status"] = actions[action]
        if action == "Renew subscription" or action == "Extend expiry date":
            if not new_expiry:
                return False
            current = client.table("academy_subscriptions").select("start_date").eq(
                "customer_id", customer_id
            ).single().execute().data
            if current.get("start_date") and new_expiry < date.fromisoformat(current["start_date"]):
                return False
            update["expiry_date"] = new_expiry.isoformat()
            update["account_status"] = "Active"
        if action == "Change subscription plan" and new_plan:
            update["plan"] = new_plan
        if action == "Mark payment as pending":
            update["payment_status"] = "Pending"
        if action == "Mark payment as overdue":
            update["payment_status"] = "Overdue"
        client.table("academy_subscriptions").update(update).eq(
            "customer_id", customer_id
        ).execute()
        _audit(actor, customer_id, action.lower().replace(" ", "_"), {
            "expiry_date": new_expiry.isoformat() if new_expiry else None,
            "plan": new_plan,
        })
        return True
    except Exception:
        return False


def record_payment(actor: str, customer_id: str, amount: float, paid_on: date,
                   method: str, reference: str, notes: str):
    if not _require_admin(actor):
        return False
    client = _client()
    if client is None or amount <= 0:
        return False
    try:
        customer = client.table("academy_accounts").select("is_special_client").eq(
            "id", customer_id
        ).single().execute().data
        if customer.get("is_special_client"):
            return False
        payment = client.table("academy_payments").insert({
            "customer_id": customer_id, "amount": float(amount),
            "paid_on": paid_on.isoformat(), "payment_method": method,
            "transaction_reference": reference.strip(), "notes": notes.strip(),
            "confirmed_by": actor,
        }).execute()
        payment_id = payment.data[0]["id"] if payment.data else None
        try:
            current = client.table("academy_subscriptions").select("amount_paid").eq(
                "customer_id", customer_id
            ).single().execute().data
            cumulative_paid = float(current.get("amount_paid") or 0) + float(amount)
            client.table("academy_subscriptions").update({
                "payment_status": "Received", "amount_paid": cumulative_paid,
                "payment_method": method, "transaction_reference": reference.strip(),
            }).eq("customer_id", customer_id).execute()
        except Exception:
            if payment_id is not None:
                client.table("academy_payments").delete().eq("id", payment_id).execute()
            raise
        _audit(actor, customer_id, "payment_recorded", {
            "amount": float(amount), "paid_on": paid_on.isoformat(),
            "method": method, "reference": reference.strip(),
        })
        return True
    except Exception:
        return False


def get_management_data():
    client = _client()
    if client is None:
        return None
    try:
        accounts = _account_rows()
        all_accounts = client.table("academy_accounts").select("username,role").neq(
            "role", "admin"
        ).limit(5000).execute().data or []
        subscriptions = _subscription_map()
        special_ids = {r["id"] for r in accounts if r.get("is_special_client")}
        payments = client.table("academy_payments").select(
            "id,customer_id,amount,paid_on,payment_method,transaction_reference,confirmed_by,notes,created_at"
        ).order("paid_on", desc=True).limit(5000).execute().data or []
        payments = [p for p in payments if p["customer_id"] not in special_ids]
        audits = client.table("academy_admin_audit").select(
            "id,customer_id,actor_username,action,details,created_at"
        ).order("created_at", desc=True).limit(2000).execute().data or []
        return {"accounts": accounts, "all_usernames": [r["username"] for r in all_accounts],
                "subscriptions": subscriptions, "payments": payments, "audits": audits}
    except Exception:
        return None


def render_customer_management():
    """Admin-only customer and subscription management page."""
    if st.session_state.get("active_role") != "admin":
        st.error("Administrator permission is required.")
        return
    st.subheader("Customer & Subscription Management")
    if not database_ready():
        st.error("Run supabase/customer_management.sql and configure the server-side Supabase URL and service-role key before managing accounts.")
        return
    data = get_management_data()
    if data is None:
        st.error("Could not load customer records. Check the migration and Supabase connection.")
        return
    accounts, subscriptions = data["accounts"], data["subscriptions"]
    today = date.today()
    joined = []
    for account in accounts:
        sub = subscriptions.get(account["id"], {})
        expiry = date.fromisoformat(sub["expiry_date"]) if sub.get("expiry_date") else None
        status = sub.get("account_status", "Pending Payment")
        if not account.get("is_active"):
            status = "Suspended"
        elif sub.get("start_date") and date.fromisoformat(sub["start_date"]) > today:
            status = "Pending Payment"
        elif status == "Active" and expiry and expiry < today:
            status = "Expired"
        elif status == "Active" and expiry and expiry <= today + timedelta(days=7):
            status = "Expiring Soon"
        joined.append({**account, **sub, "display_status": status})
    total = len(joined)
    active = sum(r["display_status"] in ("Active", "Expiring Soon") for r in joined)
    expired = sum(r["display_status"] == "Expired" for r in joined)
    suspended = sum(r["display_status"] == "Suspended" for r in joined)
    pending = sum(
        not r.get("is_special_client") and r.get("payment_status") in ("Pending", "Overdue")
        for r in joined
    )
    expiring = sum(r["display_status"] == "Expiring Soon" for r in joined)
    month_key = today.strftime("%Y-%m")
    monthly = sum(float(p["amount"]) for p in data["payments"] if str(p["paid_on"]).startswith(month_key))
    revenue = sum(float(p["amount"]) for p in data["payments"])
    metrics = st.columns(4)
    metrics[0].metric("Total customers", total)
    metrics[1].metric("Active", active)
    metrics[2].metric("Expired", expired)
    metrics[3].metric("Suspended", suspended)
    metrics = st.columns(4)
    metrics[0].metric("Pending payments", pending)
    metrics[1].metric("Expiring within 7 days", expiring)
    metrics[2].metric("Revenue this month", f"₹{monthly:,.2f}")
    metrics[3].metric("Total revenue collected", f"₹{revenue:,.2f}")
    st.divider()
    with st.expander("＋ Create a new customer", expanded=False):
        with st.form("create_customer_form", clear_on_submit=True):
            c1, c2 = st.columns(2)
            full_name = c1.text_input("Customer full name")
            username = c2.text_input("Unique username")
            password = c1.text_input("Initial password (minimum 10 characters)", type="password")
            country = c2.selectbox("Country", ["India", "Canada", "Other"])
            special_client = st.checkbox(
                "Special client (no payment tracking or revenue reporting)",
                help="Special clients can learn normally but are excluded from payment records and revenue totals."
            )
            course_access = st.multiselect("Course access", list(LIVE_COURSES), default=["Canadian French"])
            c1, c2, c3 = st.columns(3)
            plan = c1.selectbox("Subscription plan", ["Monthly", "Quarterly", "Half-yearly", "Annual", "Custom"])
            start_date = c2.date_input("Subscription start date", value=today)
            expiry_date = c3.date_input("Subscription expiry date", value=today + timedelta(days=30))
            c1, c2 = st.columns(2)
            if special_client:
                amount, payment_status = 0.0, "Pending"
                payment_method, transaction_reference = "Other", ""
                st.info("Special client: payment details will not be requested or recorded.")
            else:
                amount = c1.number_input("Amount paid (₹)", min_value=0.0, step=1.0)
                payment_status = c2.selectbox("Payment status", ["Received", "Pending", "Overdue"])
                c1, c2 = st.columns(2)
                payment_method = c1.selectbox("Payment method", ["UPI", "Bank transfer", "Cash", "Card", "Other"])
                transaction_reference = c2.text_input("Payment reference / transaction ID")
            notes = st.text_area("Internal administrator notes")
            submitted = st.form_submit_button("CREATE CUSTOMER ACCOUNT", type="primary", use_container_width=True)
        if submitted:
            if not full_name.strip() or not username.strip() or not password:
                st.error("Full name, username and password are required.")
            else:
                ok, message = create_customer(st.session_state.active_user, {
                    "full_name": full_name, "username": username, "password": password,
                    "country": country, "is_special_client": special_client,
                    "course_access": course_access, "plan": plan,
                    "start_date": start_date, "expiry_date": expiry_date,
                    "amount_paid": amount, "payment_status": payment_status,
                    "payment_method": payment_method, "transaction_reference": transaction_reference,
                    "admin_notes": notes,
                })
                (st.success if ok else st.error)(message)
                if ok:
                    st.rerun()
    st.subheader("Customer records")
    query = st.text_input("Search by customer name, username or customer ID")
    status_filter = st.multiselect("Filter by status", list(STATUSES), default=[])
    filtered = [r for r in joined if (
        not query or query.casefold() in str(r.get("full_name", "")).casefold()
        or query.casefold() in str(r.get("username", "")).casefold()
        or query.casefold() in str(r.get("id", "")).casefold()
    ) and (not status_filter or r["display_status"] in status_filter)]
    sort_by = st.selectbox("Sort customers", ["Newest first", "Name A–Z", "Expiry date"])
    if sort_by == "Name A–Z":
        filtered.sort(key=lambda r: str(r.get("full_name", "")).casefold())
    elif sort_by == "Expiry date":
        filtered.sort(key=lambda r: r.get("expiry_date") or "9999-12-31")
    else:
        filtered.sort(key=lambda r: r.get("created_at", ""), reverse=True)
    st.dataframe([{
        "Customer ID": r["id"], "Name": r.get("full_name"), "Username": r.get("username"),
        "Country": r.get("country"), "Courses": ", ".join(r.get("course_access") or []),
        "Plan": r.get("plan"), "Expiry": r.get("expiry_date"),
        "Payment": "Special client" if r.get("is_special_client") else r.get("payment_status"),
        "Status": r["display_status"],
    } for r in filtered], use_container_width=True, hide_index=True)
    if not joined:
        st.info("No customer accounts yet. Create the first account above.")
        return
    labels = {r["id"]: f'{r.get("full_name","")} · {r.get("username","")} · {r["display_status"]}' for r in filtered}
    if not labels:
        return
    selected_id = st.selectbox("Manage customer", list(labels), format_func=lambda key: labels[key])
    selected = next(r for r in joined if r["id"] == selected_id)
    sub = subscriptions.get(selected_id, {})
    with st.expander("Edit customer information", expanded=False):
        with st.form("edit_customer_form"):
            c1, c2 = st.columns(2)
            edit_name = c1.text_input("Full name", value=selected.get("full_name", ""))
            edit_username = c2.text_input("Username", value=selected.get("username", ""))
            edit_country = c1.selectbox("Country", ["India", "Canada", "Other"], index=["India", "Canada", "Other"].index(selected.get("country") or "Other"))
            special_client_edit = st.checkbox(
                "Special client (exclude from payment tracking and revenue)",
                value=bool(selected.get("is_special_client")),
                help="Existing payment history is retained securely but hidden from payment reports while this is enabled."
            )
            courses = c2.multiselect("Course access", list(LIVE_COURSES), default=[x for x in (sub.get("course_access") or ["Canadian French"]) if x in LIVE_COURSES])
            c1, c2, c3 = st.columns(3)
            edit_plan = c1.selectbox("Plan", ["Monthly", "Quarterly", "Half-yearly", "Annual", "Custom"], index=["Monthly", "Quarterly", "Half-yearly", "Annual", "Custom"].index(sub.get("plan", "Monthly")) if sub.get("plan") in ["Monthly", "Quarterly", "Half-yearly", "Annual", "Custom"] else 0)
            edit_start = c2.date_input("Start date", value=date.fromisoformat(sub["start_date"]) if sub.get("start_date") else today)
            edit_expiry = c3.date_input("Expiry date", value=date.fromisoformat(sub["expiry_date"]) if sub.get("expiry_date") else today)
            if special_client_edit:
                edit_amount = float(sub.get("amount_paid") or 0)
                edit_method = sub.get("payment_method", "Other")
                edit_ref = sub.get("transaction_reference", "")
                st.info("Special client: payment fields are hidden and existing records are retained.")
            else:
                c1, c2 = st.columns(2)
                edit_amount = c1.number_input("Amount paid (₹)", min_value=0.0, value=float(sub.get("amount_paid") or 0), step=1.0)
                edit_method = c1.selectbox("Payment method", ["UPI", "Bank transfer", "Cash", "Card", "Other"], index=["UPI", "Bank transfer", "Cash", "Card", "Other"].index(sub.get("payment_method", "Other")) if sub.get("payment_method") in ["UPI", "Bank transfer", "Cash", "Card", "Other"] else 4)
                edit_ref = c2.text_input("Transaction reference", value=sub.get("transaction_reference", ""))
            edit_notes = st.text_area("Admin notes", value=sub.get("admin_notes", ""))
            save_edit = st.form_submit_button("Save customer changes", type="primary")
        if save_edit:
            if not edit_name.strip() or not edit_username.strip() or edit_expiry < edit_start:
                st.error("Check the required fields and subscription dates.")
            elif update_customer(st.session_state.active_user, selected_id,
                {"full_name": edit_name, "username": edit_username, "country": edit_country,
                 "is_special_client": special_client_edit},
                {"plan": edit_plan, "start_date": edit_start, "expiry_date": edit_expiry,
                 "amount_paid": edit_amount,
                 "payment_method": edit_method, "transaction_reference": edit_ref,
                 "course_access": courses, "admin_notes": edit_notes}):
                st.success("Customer details updated.")
                st.rerun()
            else:
                st.error("Could not update customer details. Check username uniqueness.")
    with st.expander("Reset customer password"):
        new_password = st.text_input("New password (minimum 10 characters)", type="password", key="customer_password_reset")
        if st.button("Reset password", key="confirm_customer_password_reset"):
            if reset_customer_password(st.session_state.active_user, selected_id, new_password):
                st.success("Password reset. Deliver the new password privately.")
                st.rerun()
            else:
                st.error("Password reset failed. Use at least 10 characters.")
    st.subheader("Subscription controls")
    actions = ["Activate subscription", "Renew subscription", "Extend expiry date",
               "Change subscription plan", "Suspend account", "Reactivate account",
               "Mark payment as pending", "Mark payment as overdue",
               "Cancel subscription", "Expire subscription"]
    action = st.selectbox("Choose an administrative action", actions)
    new_expiry = st.date_input("New expiry date (for renew / extend)", value=date.fromisoformat(sub["expiry_date"]) if sub.get("expiry_date") else today + timedelta(days=30))
    new_plan = st.selectbox("New plan", ["Monthly", "Quarterly", "Half-yearly", "Annual", "Custom"], key="manage_new_plan")
    confirm = st.checkbox("I confirm this account change.", key="confirm_subscription_action")
    if st.button("Apply subscription action", type="primary", disabled=not confirm):
        if manage_subscription(st.session_state.active_user, selected_id, action, new_expiry, new_plan):
            st.success("Subscription updated. Learning progress has been preserved.")
            st.rerun()
        else:
            st.error("Subscription action failed.")
    if not selected.get("is_special_client"):
        with st.expander("Record a payment (does not renew subscription)"):
            with st.form("record_payment_form"):
                paid_amount = st.number_input("Amount received (₹)", min_value=0.01, step=1.0)
                paid_on = st.date_input("Payment date", value=today)
                paid_method = st.selectbox("Payment method", ["UPI", "Bank transfer", "Cash", "Card", "Other"], key="record_payment_method")
                paid_reference = st.text_input("Transaction reference", key="record_payment_reference")
                paid_notes = st.text_area("Payment notes", key="record_payment_notes")
                record = st.form_submit_button("Confirm payment received")
            if record:
                if record_payment(st.session_state.active_user, selected_id, paid_amount, paid_on, paid_method, paid_reference, paid_notes):
                    st.success("Payment recorded. Subscription dates were not changed.")
                    st.rerun()
                else:
                    st.error("Could not record payment.")
        st.subheader("Payment history")
        payments = [p for p in data["payments"] if p["customer_id"] == selected_id]
        st.dataframe([{"Date": p["paid_on"], "Amount": p["amount"], "Method": p["payment_method"],
                       "Reference": p.get("transaction_reference"), "Confirmed by": p["confirmed_by"],
                       "Notes": p.get("notes")} for p in payments], use_container_width=True, hide_index=True)
    else:
        st.info("Special client: payment entry and payment history are disabled for this account.")

    import csv, io
    customer_csv = io.StringIO()
    customer_writer = csv.DictWriter(customer_csv, fieldnames=[
        "customer_id", "full_name", "username", "country", "is_special_client", "course_access",
        "plan", "start_date", "expiry_date", "amount_paid", "payment_status",
        "payment_method", "transaction_reference", "account_status", "admin_notes",
    ])
    customer_writer.writeheader()
    for r in joined:
        customer_writer.writerow({
            "customer_id": r["id"], "full_name": r.get("full_name"),
            "is_special_client": r.get("is_special_client", False),
            "username": r.get("username"), "country": r.get("country"),
            "course_access": ", ".join(r.get("course_access") or []),
            "plan": r.get("plan"), "start_date": r.get("start_date"),
            "expiry_date": r.get("expiry_date"), "amount_paid": r.get("amount_paid"),
            "payment_status": r.get("payment_status"), "payment_method": r.get("payment_method"),
            "transaction_reference": r.get("transaction_reference"),
            "account_status": r.get("display_status"), "admin_notes": r.get("admin_notes"),
        })
    st.download_button("Export customer records (CSV)", customer_csv.getvalue(),
                       file_name="customer_records.csv", mime="text/csv")
    payment_csv = io.StringIO()
    if data["payments"]:
        import csv
        writer = csv.DictWriter(payment_csv, fieldnames=list(data["payments"][0].keys()))
        writer.writeheader()
        writer.writerows(data["payments"])
    st.download_button("Export payment history (CSV)", payment_csv.getvalue(),
                       file_name="payment_history.csv", mime="text/csv")
