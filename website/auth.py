from datetime import datetime, timezone
from flask import Blueprint, render_template, request, flash, redirect, url_for, session, make_response
from .models import User, Company, CompanyMember, CompanyInvite, FREE_EMAIL_DOMAINS
from signup_validation import password_error_message, validate_email
from werkzeug.security import generate_password_hash, check_password_hash
from . import db, limiter
from flask_login import login_user, login_required, logout_user, current_user
from supabase import create_client
import os
import hashlib

from email_utils import send_verification_email, verify_verification_token, public_base_url

# ---------------- Supabase Client ---------------- #
# Anon-role client for user-facing auth flows (login, sign-up, password reset request).

supabase = create_client(
    os.environ["SUPABASE_URL"],
    os.environ["SUPABASE_ANON_KEY"],
)

auth = Blueprint('auth', __name__)

def _email_rate_key():
    email = request.form.get("email", "").strip().casefold()
    return hashlib.sha256(email.encode("utf-8")).hexdigest()



def _apply_referral(new_user):
    """If this signup arrived via a referral link (?ref=CODE, stashed as a
    cookie by website/__init__.py's stash_referral_code), credit the
    referrer. Call right after a brand-new User is committed (needs new_user.id)."""
    code = request.cookies.get('ref_code')
    if not code:
        return
    referrer = User.query.filter_by(referral_code=code).first()
    if referrer and referrer.id != new_user.id:
        new_user.referred_by_user_id = referrer.id
        db.session.commit()


def _safe_next(next_url):
    """Only allow same-site relative redirects for ?next= - rejects absolute/
    protocol-relative URLs so this can't be used as an open redirect."""
    if not next_url or not next_url.startswith('/') or next_url.startswith('//'):
        return None
    return next_url


def _provision_employer(user, email_domain, company_name, signature_name=None):
    """Get-or-join a Company for a brand-new employer user. Coworkers signing
    up from the same work email domain land in the same hub (as a
    CompanyMember) instead of each spinning up a separate company - only the
    first signup from a domain actually creates the Company, and only that
    founding signup signs the Employer Platform Agreement on the Company's
    behalf."""
    existing = None
    if email_domain and email_domain not in FREE_EMAIL_DOMAINS:
        existing = Company.query.filter_by(email_domain=email_domain).first()

    if existing:
        if not CompanyMember.query.filter_by(company_id=existing.id, user_id=user.id).first():
            db.session.add(CompanyMember(company_id=existing.id, user_id=user.id))
        _clear_pending_invite(existing.id, user.email)
        db.session.commit()
        return existing

    signature_name = (signature_name or '').strip()
    if not company_name or not signature_name:
        # No real e-signature collected yet (e.g. a Supabase session syncing
        # in via login()/auth_confirm() without ever hitting the sign-up
        # form's checkbox) - don't stamp acceptance on a Company that was
        # never actually signed for. employer_required's existing redirect to
        # complete_employer_profile is the only path that creates the Company
        # from here, and that route already collects the checkbox + signature.
        return None

    company = Company(
        owner_user_id=user.id,
        name=company_name,
        email_domain=email_domain or None,
        terms_accepted_at=datetime.now(timezone.utc),
        terms_accepted_ip=request.remote_addr,
        terms_version='1.0',
        terms_signature_name=signature_name,
    )
    db.session.add(company)
    db.session.commit()
    return company


def _clear_pending_invite(company_id, email):
    """A CompanyInvite left 'pending' after the person already became a member
    some other way (domain auto-join, an admin adding them directly) would
    otherwise sit forever in the company's Pending Invitations list."""
    if not email:
        return
    CompanyInvite.query.filter_by(company_id=company_id, email=email.lower(), used=False).update({"used": True})


def _auto_join_matching_hub(user):
    """If a candidate's email domain matches an existing employer hub, promote
    them to employer and add them as a team member automatically - no
    confirmation step, since matching the same verified work-email domain is
    the same trust signal _provision_employer already uses to auto-join
    brand-new employer signups into the same hub. Returns the Company they
    joined, or None."""
    if user.role != 'candidate' or not user.email or '@' not in user.email:
        return None
    domain = user.email.split('@')[-1].lower()
    if domain in FREE_EMAIL_DOMAINS:
        return None
    hub = Company.query.filter_by(email_domain=domain).first()
    if not hub:
        return None
    user.role = 'employer'
    if not CompanyMember.query.filter_by(company_id=hub.id, user_id=user.id).first():
        db.session.add(CompanyMember(company_id=hub.id, user_id=user.id))
    _clear_pending_invite(hub.id, user.email)
    db.session.commit()
    return hub

# ------------------------------------------------ #
# ---------------- PASSWORD RESET ---------------- #
# ------------------------------------------------ #

@auth.route("/forgot-password", methods=["GET", "POST"])
@limiter.limit("5 per hour", methods=["POST"])
@limiter.shared_limit("3 per hour", scope="account-email-resends", key_func=_email_rate_key, methods=["POST"])
def forgot_password():
    if request.method == "POST":
        email = request.form.get("email")

        supabase.auth.reset_password_for_email(
            email,
            {"redirect_to": public_base_url() + "/reset-password"}
        )

        flash("Password reset email sent!", "success")
        return redirect(url_for("auth.login"))

    return render_template("forgot_password.html")



@auth.route("/reset-password", methods=["GET"])
def reset_password():
    return render_template(
        "reset_password.html",
        supabase_url=os.environ["SUPABASE_URL"],
        supabase_anon_key=os.environ["SUPABASE_ANON_KEY"],
    )


@auth.route("/reset-password/store", methods=["POST"])
def store_reset_token():
    data = request.get_json()
    session["supabase_access_token"] = data.get("access_token")
    session["supabase_refresh_token"] = data.get("refresh_token")
    return {"status": "ok"}


@auth.route("/reset-password/form", methods=["GET", "POST"])
def reset_password_form():
    if request.method == "POST":
        new_password = request.form.get("password")
        access_token = session.get("supabase_access_token")
        refresh_token = session.get("supabase_refresh_token")

        if not access_token:
            flash("Reset session expired. Try again.", "error")
            return redirect(url_for("auth.login"))

        pw_error = password_error_message(new_password)
        if pw_error:
            flash(pw_error, "error")
            return redirect(request.url)
        
        

        try:
            admin_supabase = create_client(
                os.environ["SUPABASE_URL"],
                os.environ["SUPABASE_SERVICE_ROLE_KEY"],
            )

            authed_supabase = create_client(
                os.environ["SUPABASE_URL"],
                os.environ["SUPABASE_ANON_KEY"],
            )
            authed_supabase.auth.set_session(
                access_token,
                refresh_token
            )
            
            
              # Get Supabase user
            user_response = authed_supabase.auth.get_user(access_token)
            supa_user = user_response.user
            email = (supa_user.email or '').lower()

            # Get local user
            user = User.query.filter(db.func.lower(User.email) == email).first()

            if user:
                # Block reusing old password
                if check_password_hash(user.password, new_password):
                    flash("You cannot use your old password.", "error")
                    return redirect(request.url)

            admin_supabase.auth.admin.update_user_by_id(
                supa_user.id,
                {"password": new_password}
            )

        except Exception as e:
            print("Password update error:", e)
            flash("Error updating password.", "error")
            return redirect(request.url)

        session.pop("supabase_access_token", None)
        flash("Password updated successfully!", "success")
        return redirect(url_for("auth.login"))

    return render_template("reset_password_form.html")





# ------------------------------------------------ #
# ---------------- EMAIL LOGIN ------------------- #
# ------------------------------------------------ #

@auth.route('/login', methods=['GET', 'POST'])
@limiter.limit("20 per minute; 5 per 10 seconds")
def login():
    next_url = _safe_next(request.values.get('next'))

    if current_user.is_authenticated:
        return redirect(next_url or url_for('views.home'))

    if request.method == 'POST':
        email = (request.form.get('email') or '').strip().lower()
        password = request.form.get('password')

        try:
            res = supabase.auth.sign_in_with_password({
                "email": email,
                "password": password
            })
        except Exception as e:
            err = str(e).lower()
            print("Supabase login error:", e)
            if "email not confirmed" in err or "not confirmed" in err:
                flash("Please verify your email before signing in. Check your inbox for a confirmation link.", "error")
                resp = make_response(redirect(url_for("auth.verify_email_prompt")))
                resp.set_cookie("pending_verify_email", email, max_age=900, httponly=True, samesite="Lax")
                if next_url:
                    resp.set_cookie("pending_next", next_url, max_age=900, httponly=True, samesite="Lax")
                return resp
            flash("Invalid email or password.", "error")
            return render_template("login.html", next=next_url)

        if not hasattr(res, 'user') or not res.user:
            flash("Invalid email or password.", "error")
            return render_template("login.html", next=next_url)

        if not res.user.email_confirmed_at:
            flash("Please verify your email before signing in. Check your inbox for a confirmation link.", "error")
            resp = make_response(redirect(url_for("auth.verify_email_prompt")))
            resp.set_cookie("pending_verify_email", email, max_age=900, httponly=True, samesite="Lax")
            if next_url:
                resp.set_cookie("pending_next", next_url, max_age=900, httponly=True, samesite="Lax")
            return resp

        # Ensure local user exists for Flask-Login - matched case-insensitively
        # since older rows may have been stored with whatever case the person
        # originally typed at signup.
        local_user = User.query.filter(db.func.lower(User.email) == email).first()
        if not local_user:
            meta = res.user.user_metadata or {}
            role = meta.get("role", "candidate")
            company_name = meta.get("company_name", "").strip()
            email_domain = email.split('@')[-1].lower() if '@' in email else ''

            if role == 'employer' and email_domain in FREE_EMAIL_DOMAINS:
                role = 'candidate'

            local_user = User(
                email=email,
                first_name=meta.get("full_name", ""),
                password=None,
                role=role,
                email_verified=True,
            )
            db.session.add(local_user)
            db.session.commit()
            _apply_referral(local_user)

            if role == 'employer':
                _provision_employer(local_user, email_domain, company_name)

        joined_hub = _auto_join_matching_hub(local_user)

        login_user(local_user, remember=True)
        flash("Logged in successfully!", "success")
        if joined_hub:
            flash(f"You've joined {joined_hub.name} on Avants AI.", "success")
            return redirect(url_for('employer.dashboard'))
        return redirect(next_url or url_for('views.home'))

    return render_template("login.html", next=next_url)

@auth.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('auth.login'))

# ---------------- SIGN-UP ----------------
@auth.route('/sign-up', methods=['GET', 'POST'])
@limiter.limit("10 per hour")
def sign_up():
    next_url = _safe_next(request.values.get('next'))

    if current_user.is_authenticated:
        return redirect(next_url or url_for('views.home'))

    if request.method == 'POST':
        email = (request.form.get('email') or '').strip().lower()
        first_name = request.form.get('firstName')
        password1 = request.form.get('password1')
        password2 = request.form.get('password2')
        role = request.form.get('role', 'candidate')
        company_name = request.form.get('companyName', '').strip()
        signature_name = request.form.get('signatureName', '').strip()
        employer_agreement = request.form.get('employer_agreement') == 'on'

        email_domain = email.split('@')[-1].lower() if email and '@' in email else ''

        existing_hub = None
        if role == 'employer' and email_domain and email_domain not in FREE_EMAIL_DOMAINS:
            existing_hub = Company.query.filter_by(email_domain=email_domain).first()

        if role not in ('candidate', 'employer'):
            role = 'candidate'
        if role != 'employer':
            # Switching role in the form can leave employer-only fields
            # populated; they must not leak into a candidate account.
            company_name = ''
            signature_name = ''
            employer_agreement = False

        email_error = validate_email(email, role, FREE_EMAIL_DOMAINS) if email else "Email is required."
        if email_error:
            flash(email_error, "error")
        elif password1 != password2:
            flash("Passwords do not match.", "error")
        elif password_error_message(password1, email, first_name):
            flash(password_error_message(password1, email, first_name), "error")
        elif role == 'employer' and not company_name and not existing_hub:
            flash("Company name is required for employer accounts.", "error")
        elif role == 'employer' and not existing_hub and not signature_name:
            flash("Type your full legal name to sign the Employer Platform Agreement.", "error")
        elif role == 'employer' and not existing_hub and not employer_agreement:
            flash("You must agree to the Employer Platform Agreement to create an employer account.", "error")
        else:
            try:
                admin_supa = create_client(
                    os.environ["SUPABASE_URL"],
                    os.environ["SUPABASE_SERVICE_ROLE_KEY"],
                )
                res = admin_supa.auth.admin.create_user({
                    "email": email,
                    "password": password1,
                    "user_metadata": {"full_name": first_name, "role": role, "company_name": company_name},
                    "email_confirm": False,
                })

                if not res.user:
                    flash("Something went wrong. Try again.", "error")
                    return redirect(url_for("auth.sign_up"))

                # Reuse an existing local row for this email rather than always
                # inserting a new one - covers re-signing up after the local
                # Supabase auth account was lost/deleted while our own User
                # row survived (it has no FK enforcing the two stay in sync).
                # Without this, re-signup after that kind of drift just piles
                # up another disconnected duplicate instead of fixing anything.
                existing_local = User.query.filter(db.func.lower(User.email) == email).order_by(User.id.asc()).first()
                is_new_local = existing_local is None

                if existing_local:
                    local_user = existing_local
                    local_user.first_name = first_name or local_user.first_name
                    local_user.password = generate_password_hash(password1)
                    local_user.role = role
                    local_user.email_verified = False
                    local_user.supabase_uid = res.user.id
                else:
                    local_user = User(
                        email=email,
                        first_name=first_name,
                        password=generate_password_hash(password1),
                        role=role,
                        email_verified=False,
                        supabase_uid=res.user.id,
                    )
                    db.session.add(local_user)
                db.session.commit()
                if is_new_local:
                    _apply_referral(local_user)

                if role == 'employer':
                    _provision_employer(local_user, email_domain, company_name, signature_name)
                else:
                    _auto_join_matching_hub(local_user)

                try:
                    send_verification_email(local_user)
                except Exception as mail_err:
                    print("Verification email send failed:", mail_err)

                resp = make_response(redirect(url_for("auth.verify_email_prompt")))
                resp.set_cookie("pending_verify_email", email, max_age=900, httponly=True, samesite="Lax")
                if next_url:
                    resp.set_cookie("pending_next", next_url, max_age=900, httponly=True, samesite="Lax")
                return resp

            except Exception as e:
                err = str(e).lower()
                if "already registered" in err or "already been registered" in err or "duplicate" in err:
                    flash("Email already exists. Try logging in instead.", "error")
                    return redirect(url_for("auth.login", next=next_url) if next_url else url_for("auth.login"))

                print("Signup unexpected error:", e)
                flash("Something went wrong. Try again.", "error")
                return redirect(url_for("auth.sign_up", next=next_url) if next_url else url_for("auth.sign_up"))

    return render_template("sign_up.html", next=next_url)

# ------------------------------------------------ #
# ----------- VERIFY EMAIL PROMPT PAGE ------------ #
# ------------------------------------------------ #

@auth.route("/verify-email")
def verify_email_prompt():
    email = request.cookies.get("pending_verify_email", "")
    return render_template("verify_email.html", email=email)


@auth.route("/resend-verification", methods=["POST"])
@limiter.limit("5 per hour", methods=["POST"])
@limiter.shared_limit("3 per hour", scope="account-email-resends", key_func=_email_rate_key, methods=["POST"])
def resend_verification():
    email = request.form.get("email", "").strip().lower()
    if email:
        user = User.query.filter(db.func.lower(User.email) == email).first()
        if user and not user.email_verified:
            try:
                send_verification_email(user)
            except Exception:
                pass
    flash("If that email is registered, a new confirmation link has been sent.", "success")
    resp = make_response(redirect(url_for("auth.verify_email_prompt")))
    resp.set_cookie("pending_verify_email", email, max_age=900, httponly=True, samesite="Lax")
    return resp

# ------------------------------------------------ #
# --------- SUPABASE EMAIL CONFIRMATION ----------- #
# ------------------------------------------------ #

@auth.route("/auth/confirm")
def auth_confirm():
    code = request.args.get("code")
    if not code:
        flash("Invalid confirmation link.", "error")
        return redirect(url_for("auth.login"))

    try:
        res = supabase.auth.exchange_code_for_session({"auth_code": code})
        supa_user = res.user
        if not supa_user:
            flash("Confirmation failed. Please try signing up again.", "error")
            return redirect(url_for("auth.sign_up"))

        email = (supa_user.email or '').lower()
        meta = supa_user.user_metadata or {}
        role = meta.get("role", "candidate")
        first_name = meta.get("full_name", "")
        company_name = meta.get("company_name", "").strip()
        email_domain = email.split('@')[-1].lower() if '@' in email else ''

        local_user = User.query.filter(db.func.lower(User.email) == email).first()
        is_new = local_user is None

        if not local_user:
            if role == 'employer' and email_domain in FREE_EMAIL_DOMAINS:
                role = 'candidate'

            local_user = User(
                email=email,
                first_name=first_name,
                password=None,
                role=role,
                email_verified=True,
            )
            db.session.add(local_user)
            db.session.commit()
            _apply_referral(local_user)

            if role == 'employer':
                _provision_employer(local_user, email_domain, company_name)
        else:
            local_user.email_verified = True
            db.session.commit()

        login_user(local_user, remember=True)
        flash("Email confirmed! Welcome to Avants.", "success")

        has_company = (
            Company.query.filter_by(owner_user_id=local_user.id).first()
            or CompanyMember.query.filter_by(user_id=local_user.id).first()
        )
        if is_new and local_user.role == 'employer' and not has_company:
            return redirect(url_for("auth.complete_employer_profile"))

        return redirect(url_for("views.home"))

    except Exception as e:
        print("Email confirmation error:", e)
        flash("Confirmation failed. Try signing in directly.", "error")
        return redirect(url_for("auth.login"))


# ------------------------------------------------ #
# ------------- EMAIL VERIFICATION ---------------- #
# ------------------------------------------------ #

@auth.route("/verify-email/<token>")
def verify_email(token):
    email = verify_verification_token(token)
    if not email:
        flash("That verification link is invalid or has expired.", "error")
        return redirect(url_for("auth.verify_email_prompt"))

    user = User.query.filter_by(email=email).first()
    if not user:
        flash("Account not found.", "error")
        return redirect(url_for("auth.login"))

    if not user.email_verified:
        try:
            admin_supa = create_client(
                os.environ["SUPABASE_URL"],
                os.environ["SUPABASE_SERVICE_ROLE_KEY"],
            )
            if user.supabase_uid:
                admin_supa.auth.admin.update_user_by_id(
                    user.supabase_uid, {"email_confirm": True}
                )
        except Exception as e:
            print("Supabase email confirm error:", e)

        user.email_verified = True
        db.session.commit()

    login_user(user, remember=True)
    flash("Email verified! Welcome to Avants.", "success")

    next_url = _safe_next(request.cookies.get("pending_next"))

    has_company = (
        Company.query.filter_by(owner_user_id=user.id).first()
        or CompanyMember.query.filter_by(user_id=user.id).first()
    )
    if user.role == 'employer' and not has_company:
        target = url_for("auth.complete_employer_profile")
    else:
        target = next_url or url_for("views.home")

    resp = make_response(redirect(target))
    resp.delete_cookie("pending_next")
    return resp


# ------------------------------------------------ #
# ---------------- GOOGLE OAUTH ------------------ #
# ------------------------------------------------ #


@auth.route('/login/google')
def login_google():
    """Single entry point for "Sign up with Google" and "Log in with Google".
    Which one it is only matters if there's no account yet: an existing
    account is simply signed in, whichever button was clicked. A brand-new
    *candidate* account is created on the spot; a brand-new *employer* account
    is not - Google gives no chance to collect a company name or verify a work
    domain, so that still goes through the email/password form (see
    login_google_finish)."""
    next_url = _safe_next(request.args.get("next"))

    session["oauth_role"] = "employer" if request.args.get("role") == "employer" else "candidate"
    session["oauth_intent"] = "signup" if request.args.get("intent") == "signup" else "login"
    session["oauth_next"] = next_url

    # Redirect user to Supabase Google OAuth
    res = supabase.auth.sign_in_with_oauth({
        "provider": "google",
        "options": {
            # This must match your route that serves the JS
            "redirect_to": request.host_url.rstrip("/") + "/login/google/finish"
        }
    })
    return redirect(res.url)


@auth.route("/login/google/finish")
def login_google_finish():
    code = request.args.get("code")

    if not code:
        flash("Google login failed.", "error")
        return redirect(url_for("auth.login"))

    try:
        # Exchange code for session
        res = supabase.auth.exchange_code_for_session({"auth_code": code})

        supa_user = res.user

        if not supa_user:
            flash("Google login failed.", "error")
            return redirect(url_for("auth.login"))

        email = (supa_user.email or '').lower()
        name = supa_user.user_metadata.get("full_name", "Google User")
        if not email:
            flash("Google didn't share an email address, so we couldn't sign you in.", "error")
            return redirect(url_for("auth.login"))

        # Pop all three together so a half-finished attempt can't leak its
        # role/intent into a later, unrelated Google sign-in.
        requested_role = session.pop("oauth_role", "candidate")
        intent = session.pop("oauth_intent", "login")

        local_user = User.query.filter(db.func.lower(User.email) == email).first()
        is_new_user = local_user is None

        if not local_user:
            if requested_role == 'employer':
                # No account yet, and employer accounts can't be created from a
                # Google profile alone (no company name / agreement signature).
                next_url = _safe_next(session.pop("oauth_next", None))
                flash(
                    f"We couldn't find an Avants account for {email}. Employer accounts sign up with a "
                    "work email and password - Google can sign you in once you have one.",
                    "error",
                )
                return redirect(url_for("auth.sign_up", next=next_url) if next_url else url_for("auth.sign_up"))

            local_user = User(
                email=email,
                first_name=name,
                password=None,
                role='candidate',
                email_verified=True,
            )
            db.session.add(local_user)
            db.session.commit()
            _apply_referral(local_user)
        else:
            if intent == "signup":
                role_label = "employer" if local_user.role == 'employer' else "candidate"
                flash(f"Welcome back - you already have an Avants {role_label} account, so we signed you in.", "success")

        joined_hub = _auto_join_matching_hub(local_user)

        login_user(local_user, remember=True)
        next_url = _safe_next(session.pop("oauth_next", None))

        if is_new_user and local_user.role == 'employer':
            return redirect(url_for("auth.complete_employer_profile"))

        if joined_hub:
            flash(f"You've joined {joined_hub.name} on Avants AI.", "success")
            return redirect(url_for('employer.dashboard'))

        return redirect(next_url or url_for("views.home"))

    except Exception as e:
        print("Google OAuth error:", e)
        flash("Google login failed.", "error")
        return redirect(url_for("auth.login"))


@auth.route("/employer-email-conflict", methods=["GET", "POST"])
def employer_email_conflict():
    """Landing spot for a Google sign-up that asked for an employer account
    but only offered a personal-domain email - see login_google_finish."""
    email = session.get('oauth_pending_email')
    name = session.get('oauth_pending_name')
    if not email:
        return redirect(url_for('auth.sign_up'))

    if request.method == "POST":
        choice = request.form.get('choice')
        session.pop('oauth_pending_email', None)
        session.pop('oauth_pending_name', None)
        next_url = _safe_next(session.pop('oauth_next', None))

        if choice == 'candidate':
            local_user = User.query.filter(db.func.lower(User.email) == email.lower()).first()
            if not local_user:
                local_user = User(email=email, first_name=name, password=None, role='candidate', email_verified=True)
                db.session.add(local_user)
                db.session.commit()
                _apply_referral(local_user)
            login_user(local_user, remember=True)
            flash("Signed up as a candidate account.", "success")
            return redirect(next_url or url_for('views.home'))

        return redirect(url_for('auth.sign_up', next=next_url) if next_url else url_for('auth.sign_up'))

    return render_template("employer_email_conflict.html", email=email)


@auth.route("/complete-employer-profile", methods=["GET", "POST"])
@login_required
def complete_employer_profile():
    """Google OAuth has no form step, so a brand-new employer signup lands
    here to give their company a name before they can post jobs."""
    if current_user.role != 'employer':
        return redirect(url_for("views.home"))

    if Company.query.filter_by(owner_user_id=current_user.id).first():
        return redirect(url_for("views.home"))

    if CompanyMember.query.filter_by(user_id=current_user.id).first():
        return redirect(url_for("views.home"))

    email_domain = current_user.email.split('@')[-1].lower() if current_user.email and '@' in current_user.email else ''
    existing_hub = None
    if email_domain and email_domain not in FREE_EMAIL_DOMAINS:
        existing_hub = Company.query.filter_by(email_domain=email_domain).first()

    if existing_hub:
        db.session.add(CompanyMember(company_id=existing_hub.id, user_id=current_user.id))
        _clear_pending_invite(existing_hub.id, current_user.email)
        db.session.commit()
        flash(f"You've joined {existing_hub.name} - your teammates are already set up here.", "success")
        return redirect(url_for("views.home"))

    if request.method == "POST":
        company_name = request.form.get("companyName", "").strip()
        signature_name = request.form.get("signatureName", "").strip()
        agreed = request.form.get("agreement") == "on"

        if not company_name:
            flash("Company name is required.", "error")
            return render_template("complete_employer_profile.html")
        if not signature_name or not agreed:
            flash("Type your full legal name and agree to the Employer Platform Agreement to continue.", "error")
            return render_template("complete_employer_profile.html")

        company = Company(
            owner_user_id=current_user.id,
            name=company_name,
            email_domain=email_domain or None,
            terms_accepted_at=datetime.now(timezone.utc),
            terms_accepted_ip=request.remote_addr,
            terms_version='1.0',
            terms_signature_name=signature_name,
        )
        db.session.add(company)
        db.session.commit()

        flash("Company profile saved! You're all set.", "success")
        return redirect(url_for("views.home"))

    return render_template("complete_employer_profile.html")
