# Manual customer and subscription management

The administrator-only **Customer & Subscription Management** section lets the Admin account create customer logins, set course access and expiry dates, record payments collected outside the app, renew/suspend/reactivate accounts, reset passwords, and export customer/payment CSV files.

## Required one-time setup

1. Open the Supabase project used by this app.
2. Run the complete SQL file `supabase/customer_management.sql` in the Supabase SQL Editor.
3. In Streamlit Community Cloud → App settings → Secrets, keep the initial Admin login in the existing `[users]` section and configure the existing server-side Supabase section:

```toml
[users]
Admin = "YOUR_EXISTING_ADMIN_PASSWORD"

[supabase]
url = "https://YOUR_PROJECT.supabase.co"
service_role_key = "YOUR_SERVICE_ROLE_KEY"
```

Do not put real credentials in GitHub or chat. The service-role key must remain in Streamlit Secrets; it must never be sent to a browser or customer.

## First login / legacy account migration

On the first successful Admin login after the migration, existing accounts in `[users]` are imported into `academy_accounts` with bcrypt password hashes. The plaintext passwords are not written to Supabase. The exact `Admin` username receives the administrator role. `Parth Sharma` remains an internal learner and keeps the Angolan Portuguese course rule. Other existing learner accounts are created as managed customers with **Pending Payment** status and a placeholder expiry date; set their correct payment details and membership dates in the Admin page before restoring their access.

After Admin has successfully logged in once, the Admin account is authenticated from its hashed database record. You may then remove migrated learner entries from `[users]` after confirming the database migration and customer records. Keep the initial Admin Secrets entry until its first successful database migration is confirmed.

## Manual operation

- **Create customer:** choose username/password, country, Canadian French course access, plan, dates and initial payment status. Passwords are bcrypt-hashed and cannot be retrieved after creation. Deliver the password privately.
- **Record payment:** use the payment-history form. It records the amount, date, method, reference and confirming administrator. It does not extend the expiry date or renew a subscription.
- **Renew / extend:** select the action and enter the exact new expiry date. Learning progress is stored separately and is not reset.
- **Suspend / reactivate / cancel / expire:** apply the action after checking the confirmation box. Access is checked server-side on each request.
- **Password reset:** set a new password; deliver it privately.
- **CSV exports:** customer and payment exports do not include password hashes or authentication secrets.

## Security and access model

The new account, subscription, payment and audit tables have RLS enabled and revoke direct access from `anon` and `authenticated`. The trusted Streamlit server accesses them with the server-side service-role key. All password values are stored as bcrypt hashes. The Admin dashboard checks the authenticated role; customer records are not exposed to learners. If a managed customer membership check fails, access is denied.

The current public course offering is Canadian French. Angolan Portuguese remains restricted to the existing internal `Parth Sharma` learner account. No public registration, email registration, payment gateway or automatic collection is added.


## Special clients (payment-exempt)

When creating or editing a customer, select **Special client (no payment tracking or revenue reporting)** to make the account payment-exempt. Special clients can still log in, use their assigned course, and remain subject to their manually set subscription start and expiry dates. They are excluded from pending-payment counts, payment history views, payment CSV exports, and revenue totals. The app refuses to record payments against a special-client account. Existing payment records are retained in the database and are hidden from reports while the special-client flag is enabled. This is separate from the internal Parth Sharma account, which does not use customer subscriptions.
