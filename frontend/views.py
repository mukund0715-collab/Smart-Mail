import email
import imaplib
import json
from email.header import decode_header
from email.utils import parseaddr, parsedate_to_datetime

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db.models import Count, Q
from django.db.models.functions import Lower
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.models import ActionItem, EmailMetadata, EmailRecord, GeneratedReply
from processing.llm_gemini import extract_and_draft_reply_sync
from processing.classifier import classify_email_local

import smtplib
from email.message import EmailMessage


# Exact mapping requested
INTENT_DISPLAY_MAP = {
    "sales_inquiry": "Offer",
    "bug_report": "Report",
    "support_ticket": "Support",
    "meeting_request": "Request",
    "meeting_requeest": "Request",
    "offer": "Offer",
    "report": "Report",
    "support": "Support",
    "request": "Request",
    "spam": "Spam",
}

REVERSE_INTENT_MAP = {
    "offer": ["sales_inquiry", "offer"],
    "report": ["bug_report", "Bug_report", "report"],
    "support": ["support_ticket", "support"],
    "request": ["meeting_request", "meeting_requeest", "request"],
}


def map_intent_label(raw_value):
    if not raw_value:
        return "Pending"
    key = str(raw_value).strip().lower()
    return INTENT_DISPLAY_MAP.get(key, str(raw_value).replace("_", " ").title())


def custom_login_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard")

    error = None
    if request.method == "POST":
        email_addr = request.POST.get("email_address", "").strip().lower()
        password = request.POST.get("password", "").strip()
        app_password = request.POST.get("app_password", "").replace(" ", "").strip()

        if not email_addr or not password or not app_password:
            error = "Please enter your Gmail address, workspace password, and 16-digit App Password."
        elif len(app_password) != 16:
            error = "Gmail App Passwords must be 16 characters (spaces are removed automatically)."
        else:
            user = authenticate(request, username=email_addr, password=password)
            if user is None:
                if not User.objects.filter(username=email_addr).exists():
                    user = User.objects.create_user(
                        username=email_addr, email=email_addr, password=password
                    )
                else:
                    error = "Incorrect workspace password for this email account."

            if user is not None and not error:
                login(request, user)
                # Store credentials ONLY in this user's session (never os.environ)
                request.session["imap_user"] = email_addr
                request.session["imap_app_password"] = app_password
                return redirect("dashboard")

    return render(request, "frontend/login.html", {"error": error})


def custom_logout_view(request):
    logout(request)
    return redirect("login")


@login_required
def dashboard(request):
    view_mode = request.GET.get("folder", "inbox")
    selected_intent = request.GET.get("intent", "")
    sort_by = request.GET.get("sort", "recent")

    base_qs = (
        EmailRecord.objects.filter(user=request.user)
        .select_related("metadata", "generated_reply")
        .prefetch_related("action_items")
    )

    spam_qs = base_qs.filter(metadata__intent_category__iexact="spam")
    non_spam_qs = base_qs.exclude(metadata__intent_category__iexact="spam")

    total_count = non_spam_qs.count()
    priority_count = non_spam_qs.filter(metadata__priority_flag=True).count()
    spam_count = spam_qs.count()
    pending_reply_count = non_spam_qs.filter(
        generated_reply__isnull=False, generated_reply__approved=False
    ).count()
    unprocessed_count = base_qs.filter(metadata__isnull=True).count()

    if view_mode == "spam":
        emails_qs = spam_qs
    elif view_mode == "priority":
        emails_qs = non_spam_qs.filter(metadata__priority_flag=True)
    else:
        emails_qs = non_spam_qs

    # Filter by either raw DB value or mapped label (Offer, Report, Support, Request)
    if selected_intent and view_mode != "spam":
        slug = selected_intent.strip().lower()
        possible_raw_values = [
            v.lower() for v in REVERSE_INTENT_MAP.get(slug, [slug])
        ]
        emails_qs = emails_qs.annotate(
            intent_lower=Lower("metadata__intent_category")
        ).filter(intent_lower__in=possible_raw_values + [slug])

    sort_map = {
        "recent": "-received_at",
        "oldest": "received_at",
        "priority": "-metadata__priority_flag",
        "sentiment_asc": "metadata__sentiment_score",
        "sentiment_desc": "-metadata__sentiment_score",
        "sender": "sender_email",
    }
    emails = list(emails_qs.order_by(sort_map.get(sort_by, "-received_at")))

    # Attach clean display_intent directly onto each email object for the template
    for em in emails:
        raw_cat = em.metadata.intent_category if hasattr(em, "metadata") and em.metadata else None
        em.display_intent = map_intent_label(raw_cat)

    # Aggregate counts by the clean mapped labels (Offer, Report, Support, Request)
    raw_counts = (
        non_spam_qs.exclude(metadata__intent_category__isnull=True)
        .exclude(metadata__intent_category="")
        .values("metadata__intent_category")
        .annotate(count=Count("id"))
    )
    aggregated_intents = {}
    for item in raw_counts:
        raw_val = item["metadata__intent_category"]
        clean_lbl = map_intent_label(raw_val)
        key_slug = clean_lbl.lower()
        if key_slug not in aggregated_intents:
            aggregated_intents[key_slug] = {"value": key_slug, "label": clean_lbl, "count": 0}
        aggregated_intents[key_slug]["count"] += item["count"]

    # Ensure the 4 primary categories always appear in the filter bar
    for default_slug, default_label in [("offer", "Offer"), ("report", "Report"), ("support", "Support"), ("request", "Request")]:
        if default_slug not in aggregated_intents:
            aggregated_intents[default_slug] = {"value": default_slug, "label": default_label, "count": 0}

    dynamic_intents = list(aggregated_intents.values())

    # Sidebar Tasks
    sidebar_tasks = (
        ActionItem.objects.filter(email__user=request.user)
        .select_related("email")
        .order_by("is_completed", "-id")[:30]
    )
    pending_task_count = ActionItem.objects.filter(
        email__user=request.user, is_completed=False
    ).count()

    return render(
        request,
        "frontend/dashboard.html",
        {
            "emails": emails,
            "view_mode": view_mode,
            "selected_intent": selected_intent.lower(),
            "sort_by": sort_by,
            "total_count": total_count,
            "priority_count": priority_count,
            "spam_count": spam_count,
            "pending_reply_count": pending_reply_count,
            "unprocessed_count": unprocessed_count,
            "dynamic_intents": dynamic_intents,
            "sidebar_tasks": sidebar_tasks,
            "pending_task_count": pending_task_count,
        },
    )


@login_required
def email_detail(request, pk):
    email_obj = get_object_or_404(
        EmailRecord.objects.select_related("metadata", "generated_reply").prefetch_related("action_items"),
        pk=pk,
        user=request.user,
    )
    raw_cat = email_obj.metadata.intent_category if hasattr(email_obj, "metadata") and email_obj.metadata else None
    email_obj.display_intent = map_intent_label(raw_cat)

    sidebar_tasks = (
        ActionItem.objects.filter(email__user=request.user)
        .select_related("email")
        .order_by("is_completed", "-id")[:20]
    )
    return render(
        request,
        "frontend/email_detail.html",
        {"email": email_obj, "sidebar_tasks": sidebar_tasks},
    )


@login_required
def tasks_manager_view(request):
    filter_status = request.GET.get("status", "all")
    tasks_qs = (
        ActionItem.objects.filter(email__user=request.user)
        .select_related("email", "email__metadata")
        .order_by("is_completed", "-id")
    )

    if filter_status == "pending":
        tasks = list(tasks_qs.filter(is_completed=False))
    elif filter_status == "completed":
        tasks = list(tasks_qs.filter(is_completed=True))
    else:
        tasks = list(tasks_qs)

    for t in tasks:
        raw_cat = t.email.metadata.intent_category if hasattr(t.email, "metadata") and t.email.metadata else None
        t.display_intent = map_intent_label(raw_cat)

    recent_emails = EmailRecord.objects.filter(user=request.user).order_by("-received_at")[:25]

    return render(
        request,
        "frontend/tasks.html",
        {
            "tasks": tasks,
            "filter_status": filter_status,
            "total_tasks": tasks_qs.count(),
            "pending_tasks": tasks_qs.filter(is_completed=False).count(),
            "completed_tasks": tasks_qs.filter(is_completed=True).count(),
            "recent_emails": recent_emails,
        },
    )


@login_required
@require_POST
def update_reply(request, email_id):
    email_obj = get_object_or_404(EmailRecord, pk=email_id, user=request.user)
    data = json.loads(request.body or "{}")
    reply, _ = GeneratedReply.objects.get_or_create(email=email_obj)
    reply.draft_body = data.get("draft_body", reply.draft_body)
    reply.approved = bool(data.get("approved", False))
    reply.save()
    return JsonResponse({"status": "ok", "approved": reply.approved})


@login_required
@require_POST
def toggle_action_item(request, action_id):
    item = get_object_or_404(ActionItem, pk=action_id, email__user=request.user)
    item.is_completed = not item.is_completed
    item.save()
    return JsonResponse({"id": item.id, "is_completed": item.is_completed})

@login_required
@require_POST
def create_manual_task(request):
    data = json.loads(request.body or "{}")
    desc = data.get("task_description", "").strip()
    email_id = data.get("email_id")

    if not desc:
        return JsonResponse({"error": "Task description cannot be empty."}, status=400)

    email_obj = (
        EmailRecord.objects.filter(pk=email_id, user=request.user).first()
        if email_id
        else EmailRecord.objects.filter(user=request.user).order_by("-received_at").first()
    )
    if not email_obj:
        email_obj = EmailRecord.objects.create(
            user=request.user,
            message_id=f"local-task-{request.user.id}-{timezone.now().timestamp()}",
            sender_email=request.user.username,
            subject="Manual Workspace Task",
            raw_body="Task created directly in Smart-Mail OS.",
            received_at=timezone.now(),
        )

    task = ActionItem.objects.create(email=email_obj, task_description=desc, is_completed=False)
    return JsonResponse(
        {
            "id": task.id,
            "task_description": task.task_description,
            "email_subject": email_obj.subject or "(no subject)",
            "email_id": email_obj.id,
        }
    )

@login_required
@require_POST
def delete_action_item(request, action_id):
    task = get_object_or_404(ActionItem, pk=action_id, email__user=request.user)
    task.delete()
    return JsonResponse({"deleted": True})


@login_required
@require_POST
def trigger_generate_reply(request, email_id):
    email_obj = get_object_or_404(EmailRecord, pk=email_id, user=request.user)
    subject = email_obj.subject or "No Subject"
    body = email_obj.raw_body or ""

    raw_intent = (
        email_obj.metadata.intent_category
        if hasattr(email_obj, "metadata") and email_obj.metadata
        else "General"
    )
    clean_intent = map_intent_label(raw_intent)
    sentiment = (
        email_obj.metadata.sentiment_score
        if hasattr(email_obj, "metadata") and email_obj.metadata and email_obj.metadata.sentiment_score is not None
        else 0.0
    )

    try:
        parsed_response = extract_and_draft_reply_sync(subject, body, clean_intent, sentiment)

        reply, _ = GeneratedReply.objects.get_or_create(email=email_obj)
        reply.summary = parsed_response.summary
        reply.draft_body = parsed_response.draft_reply
        reply.approved = False
        reply.save()

        email_obj.action_items.all().delete()
        for item in parsed_response.action_items:
            ActionItem.objects.create(
                email=email_obj,
                task_description=item.task_description,
            )

        return JsonResponse({"status": "Success"})
    except Exception as e:
        return JsonResponse({"error": str(e)}, status=500)



@login_required
@require_POST
def fetch_now(request):
    """Pulls the next batch of unsynced emails from Gmail IMAP (newest first)."""
    imap_user = request.session.get("imap_user", "")
    imap_pass = request.session.get("imap_app_password", "")
    imap_host = getattr(settings, "IMAP_HOST", "imap.gmail.com")

    if not imap_user or not imap_pass:
        return JsonResponse(
            {"error": "Missing App Password. Please log out and sign in with your 16-digit Gmail App Password."},
            status=400,
        )

    data = json.loads(request.body or "{}")
    batch_size = min(int(data.get("batch_size", 15)), 50)  # Pull up to 15 new emails per click
    max_scan = 300  # Cap header checks per click to prevent timeouts on large inboxes

    existing_ids = set(
        EmailRecord.objects.filter(user=request.user).values_list("message_id", flat=True)
    )

    fetched_count = 0
    scanned = 0
    try:
        mail = imaplib.IMAP4_SSL(imap_host)
        mail.login(imap_user, imap_pass)
        mail.select("inbox")

        status, messages = mail.search(None, "ALL")
        if status == "OK" and messages[0]:
            all_ids = messages[0].split()
            for num in reversed(all_ids):
                if fetched_count >= batch_size or scanned >= max_scan:
                    break
                scanned += 1

                # Lightweight header peek to skip already-synced emails without downloading bodies
                _, hdr_data = mail.fetch(num, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])")
                raw_hdr = next((p[1] for p in hdr_data if isinstance(p, tuple)), b"")
                hdr_msg = email.message_from_bytes(raw_hdr)
                msg_id = (hdr_msg.get("Message-ID") or f"imap-{imap_user}-{num.decode()}").strip()

                if msg_id in existing_ids:
                    continue

                # Fetch full message only for unsynced emails (BODY.PEEK[] preserves unread status)
                _, msg_data = mail.fetch(num, "(BODY.PEEK[])")
                for response_part in msg_data:
                    if isinstance(response_part, tuple):
                        msg = email.message_from_bytes(response_part[1])
                        msg_id = (msg.get("Message-ID") or f"imap-{imap_user}-{num.decode()}").strip()

                        if msg_id in existing_ids:
                            continue

                        raw_subj = msg.get("Subject") or "(no subject)"
                        decoded_parts = decode_header(raw_subj)
                        subject = ""
                        for part, enc in decoded_parts:
                            if isinstance(part, bytes):
                                subject += part.decode(enc or "utf-8", errors="ignore")
                            else:
                                subject += str(part)

                        sender = email.utils.parseaddr(msg.get("From", ""))[1] or msg.get("From", "Unknown")

                        body = ""
                        if msg.is_multipart():
                            for part in msg.walk():
                                if part.get_content_type() == "text/plain" and "attachment" not in str(part.get("Content-Disposition")):
                                    payload = part.get_payload(decode=True)
                                    if payload:
                                        body = payload.decode(part.get_content_charset() or "utf-8", errors="ignore")
                                        break
                        else:
                            payload = msg.get_payload(decode=True)
                            if payload:
                                body = payload.decode(msg.get_content_charset() or "utf-8", errors="ignore")

                        try:
                            rec_date = parsedate_to_datetime(msg.get("Date"))
                            if timezone.is_naive(rec_date):
                                rec_date = timezone.make_aware(rec_date)
                        except Exception:
                            rec_date = timezone.now()

                        record = EmailRecord.objects.create(
                            user=request.user,
                            message_id=msg_id,
                            sender_email=sender,
                            subject=subject[:250],
                            raw_body=body or "(Empty message body)",
                            received_at=rec_date,
                        )
                        existing_ids.add(msg_id)

                        intent_cat, sentiment_val, is_urgent = classify_email_local(subject, body)
                        EmailMetadata.objects.update_or_create(
                            email=record,
                            defaults={
                                "intent_category": intent_cat,
                                "sentiment_score": sentiment_val,
                                "priority_flag": is_urgent,
                            },
                        )
                        fetched_count += 1
        mail.logout()
        return JsonResponse({"status": "ok", "fetched": fetched_count})
    except Exception as e:
        return JsonResponse({"error": f"IMAP Sync Error: {str(e)}"}, status=500)

@login_required
@require_POST
def delete_email(request, email_id):
    email_obj = get_object_or_404(EmailRecord, pk=email_id, user=request.user)
    email_obj.delete()
    return JsonResponse({"deleted": True, "id": email_id})


@login_required
@require_POST
def reclassify_pending(request):
    """Classifies the logged-in user's emails that are missing metadata or stuck on Pending."""
    pending_emails = EmailRecord.objects.filter(user=request.user).filter(
        Q(metadata__isnull=True)
        | Q(metadata__intent_category__isnull=True)
        | Q(metadata__intent_category__in=["", "Pending"])
    ).distinct()

    count = 0
    for record in pending_emails:
        intent, sentiment, is_urgent = classify_email_local(
            record.subject or "", record.raw_body or ""
        )
        EmailMetadata.objects.update_or_create(
            email=record,
            defaults={
                "intent_category": intent,
                "sentiment_score": sentiment,
                "priority_flag": is_urgent,
            },
        )
        count += 1
    return JsonResponse({"reclassified": count})

@login_required
@require_POST
def send_reply_email(request, email_id):
    """Sends the reply directly via Gmail SMTP using the logged-in App Password."""
    email_obj = get_object_or_404(EmailRecord, pk=email_id, user=request.user)
    data = json.loads(request.body or "{}")
    draft_body = (data.get("draft_body") or "").strip()

    if not draft_body:
        return JsonResponse({"error": "Reply body cannot be empty."}, status=400)
    
    smtp_user = request.session.get("imap_user", "")
    smtp_pass = request.session.get("imap_app_password", "")

    if not smtp_user or not smtp_pass:
        return JsonResponse(
            {"error": "Missing Gmail App Password. Log out and sign in again with your 16-digit App Password."},
            status=400,
        )

    recipient = parseaddr(email_obj.sender_email or "")[1] or (email_obj.sender_email or "").strip()
    if not recipient or "@" not in recipient:
        return JsonResponse({"error": f"Invalid recipient address: {email_obj.sender_email}"}, status=400)

    raw_subject = (email_obj.subject or "(no subject)").strip()
    reply_subject = raw_subject if raw_subject.lower().startswith("re:") else f"Re: {raw_subject}"

    msg = EmailMessage()
    msg["From"] = smtp_user
    msg["To"] = recipient
    msg["Subject"] = reply_subject
    msg.set_content(draft_body)

    # Preserve Gmail thread if original message has a valid RFC Message-ID
    orig_msg_id = (email_obj.message_id or "").strip()
    if orig_msg_id.startswith("<") and orig_msg_id.endswith(">"):
        msg["In-Reply-To"] = orig_msg_id
        msg["References"] = orig_msg_id

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as server:
            server.login(smtp_user, smtp_pass)
            server.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        return JsonResponse(
            {"error": "Gmail SMTP authentication failed. Check your 16-digit App Password."},
            status=401,
        )
    except Exception as e:
        return JsonResponse({"error": f"Failed to send email: {str(e)}"}, status=500)

    # Save final sent text and mark reply as approved
    reply, _ = GeneratedReply.objects.get_or_create(email=email_obj)
    reply.draft_body = draft_body
    reply.approved = True
    reply.save()

    return JsonResponse({"status": "sent", "to": recipient, "subject": reply_subject})

@login_required
@require_POST
def remove_from_spam(request, email_id):
    """Moves an email out of Spam into its top non-spam category."""
    email_obj = get_object_or_404(EmailRecord, pk=email_id, user=request.user)
    data = json.loads(request.body or "{}")
    manual_intent = (data.get("intent") or "").strip()

    intent, sentiment, is_urgent = classify_email_local(
        email_obj.subject or "",
        email_obj.raw_body or "",
        exclude_spam=True,
    )
    if manual_intent and manual_intent.lower() != "spam":
        intent = map_intent_label(manual_intent)

    EmailMetadata.objects.update_or_create(
        email=email_obj,
        defaults={
            "intent_category": intent,
            "sentiment_score": sentiment,
            "priority_flag": is_urgent,
        },
    )
    return JsonResponse({"status": "ok", "id": email_obj.id, "new_intent": intent})