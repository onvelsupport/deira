import logging
import uuid
from decimal import Decimal
from io import BytesIO

import requests
import stripe

from django.shortcuts import render, get_object_or_404, redirect
from django.conf import settings
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.template.loader import render_to_string
from django.db import transaction
from django.utils import timezone

from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm

from .models import Product, ProductSize, Order, OrderItem
from .forms import CheckoutForm


logger = logging.getLogger(__name__)


# =========================================================
# PAYMENT METHOD LABEL
# =========================================================

def get_payment_method_label(session, api_key=None):

    try:
        payment_intent_id = session.get("payment_intent")

        if not payment_intent_id:
            return "CARD"

        payment_intent = stripe.PaymentIntent.retrieve(
            payment_intent_id,
            expand=["latest_charge"],
            api_key=api_key,
        )

        latest_charge = payment_intent.get("latest_charge")

        if not latest_charge:
            return "CARD"

        payment_method_details = latest_charge.get(
            "payment_method_details", {}
        )

        pm_type = payment_method_details.get("type")

        if pm_type == "card":

            card = payment_method_details.get("card", {})
            wallet = card.get("wallet")

            if wallet:

                wallet_type = wallet.get("type")

                if wallet_type == "apple_pay":
                    return "APPLE PAY"

                if wallet_type == "google_pay":
                    return "GOOGLE PAY"

                if wallet_type == "samsung_pay":
                    return "SAMSUNG PAY"

            brand = card.get("brand")

            if brand:
                return brand.replace("_", " ").upper()

            return "CARD"

        if pm_type:
            return pm_type.replace("_", " ").upper()

        return "CARD"

    except Exception:
        logger.exception("Could not determine payment method")
        return "CARD"


# =========================================================
# ORDER CONFIRMATION EMAIL
# =========================================================

def send_order_confirmation_email(
    order,
    session,
    api_key=None,
    payment_method=None,
):

    if not settings.RESEND_API_KEY:
        raise RuntimeError("RESEND_API_KEY is not configured.")

    order_items = order.items.all()

    payment_method_label = (
        payment_method
        or get_payment_method_label(
            session,
            api_key=api_key,
        )
    )

    subject = f"DEIRA Order Confirmation #{order.order_number}"

    context = {
        "order": order,
        "order_items": order_items,
        "tracking_url": "https://deira.shop/track-order/",
        "payment_method": payment_method_label,
        "subtotal": order.total_price,
        "delivery_cost": 0,
        "delivery_discount": 0,
        "discount": 0,
        "total": order.total_price,
    }

    text_content = render_to_string(
        "store/emails/order_confirmation.txt",
        context,
    )

    html_content = render_to_string(
        "store/emails/order_confirmation.html",
        context,
    )

    response = requests.post(
        "https://api.resend.com/emails",
        headers={
            "Authorization": (
                f"Bearer {settings.RESEND_API_KEY}"
            ),
            "Content-Type": "application/json",
            "Idempotency-Key": (
                f"deira-order-confirmation-{order.pk}"
            ),
        },
        json={
            "from": settings.DEFAULT_FROM_EMAIL,
            "to": [order.email],
            "subject": subject,
            "html": html_content,
            "text": text_content,
        },
        timeout=10,
    )

    if not response.ok:
        logger.error(
            "Resend returned HTTP %s for order %s",
            response.status_code,
            order.pk,
        )

    response.raise_for_status()

    result = response.json()

    logger.info(
        "Order confirmation accepted by Resend for order %s",
        order.pk,
    )

    return result


# =========================================================
# SEND CONFIRMATION ONCE
# =========================================================

def confirm_order_email_once(
    order_id,
    session=None,
    api_key=None,
    payment_method=None,
):

    with transaction.atomic():

        order = Order.objects.select_for_update().get(
            pk=order_id
        )

        if not order.is_paid:
            return

        if order.confirmation_email_sent_at:
            return

        send_order_confirmation_email(
            order,
            session or {},
            api_key=api_key,
            payment_method=payment_method,
        )

        order.confirmation_email_sent_at = timezone.now()

        order.save(
            update_fields=["confirmation_email_sent_at"]
        )


# =========================================================
# HOME
# =========================================================

def home(request):

    products = Product.objects.all().order_by(
        "-created_at"
    )

    return render(
        request,
        "store/index.html",
        {
            "products": products,
        },
    )


# =========================================================
# PRODUCT DETAILS
# =========================================================

def product_detail(request, slug):

    product = get_object_or_404(
        Product,
        slug=slug,
    )

    return render(
        request,
        "store/product_detail.html",
        {
            "product": product,
        },
    )


# =========================================================
# ADD TO CART
# =========================================================

def add_to_cart(request, product_id):

    product = get_object_or_404(
        Product,
        id=product_id,
    )

    if request.method != "POST":
        return redirect(
            "product_detail",
            slug=product.slug,
        )

    selected_size = request.POST.get(
        "size", ""
    ).strip()

    if product.sizes.exists():

        if not selected_size:
            return redirect(
                "product_detail",
                slug=product.slug,
            )

        size_obj = get_object_or_404(
            ProductSize,
            product=product,
            size=selected_size,
        )

        if size_obj.stock < 1:
            messages.error(
                request,
                "This size is currently out of stock.",
            )

            return redirect(
                "product_detail",
                slug=product.slug,
            )

    else:
        selected_size = None

    cart = request.session.get("cart", {})

    cart_key = (
        f"{product_id}_{selected_size}"
        if selected_size
        else str(product_id)
    )

    if cart_key in cart:

        cart[cart_key]["quantity"] += 1

    else:

        cart[cart_key] = {
            "product_id": product_id,
            "size": selected_size,
            "quantity": 1,
        }

    request.session["cart"] = cart
    request.session.modified = True

    return redirect("cart")


# =========================================================
# CART
# =========================================================

def cart_view(request):

    cart = request.session.get("cart", {})

    cart_items = []
    total = Decimal("0.00")

    for cart_key, item_data in cart.items():

        product = get_object_or_404(
            Product,
            id=item_data["product_id"],
        )

        quantity = int(item_data["quantity"])
        size = item_data.get("size")

        item_total = product.price * quantity

        total += item_total

        cart_items.append({
            "cart_key": cart_key,
            "product": product,
            "size": size,
            "quantity": quantity,
            "item_total": item_total,
        })

    return render(
        request,
        "store/cart.html",
        {
            "cart_items": cart_items,
            "total": total,
        },
    )


# =========================================================
# REMOVE CART ITEM
# =========================================================

def remove_from_cart(request, cart_key):

    cart = request.session.get("cart", {})

    if cart_key in cart:
        del cart[cart_key]

    request.session["cart"] = cart
    request.session.modified = True

    return redirect("cart")


# =========================================================
# UPDATE CART QUANTITY
# =========================================================

def update_cart_quantity(request, cart_key, action):

    cart = request.session.get("cart", {})

    if cart_key in cart:

        if action == "increase":

            cart[cart_key]["quantity"] += 1

        elif action == "decrease":

            cart[cart_key]["quantity"] -= 1

            if cart[cart_key]["quantity"] <= 0:
                del cart[cart_key]

    request.session["cart"] = cart
    request.session.modified = True

    return redirect("cart")


# =========================================================
# INFORMATION PAGES
# =========================================================

def terms(request):
    return render(request, "store/terms.html")


def refund(request):
    return render(request, "store/refund.html")


def contact(request):
    return render(request, "store/contact.html")


def privacy(request):
    return render(request, "store/privacy.html")


# =========================================================
# CHECKOUT
# =========================================================

def checkout_view(request):

    cart = request.session.get("cart", {})

    cart_items = []
    total = Decimal("0.00")

    if not cart:
        return redirect("cart")

    for cart_key, item_data in cart.items():

        product = get_object_or_404(
            Product,
            id=item_data["product_id"],
        )

        quantity = int(item_data["quantity"])
        size = item_data.get("size")

        item_total = product.price * quantity

        total += item_total

        cart_items.append({
            "cart_key": cart_key,
            "product": product,
            "size": size,
            "quantity": quantity,
            "item_total": item_total,
        })

    if request.method == "POST":

        form = CheckoutForm(request.POST)

        if form.is_valid():

            payment_method = request.POST.get(
                "payment_method"
            )

            stripe_account = request.POST.get(
                "stripe_account", "a"
            )

            if stripe_account == "b":

                selected_stripe_key = (
                    settings.STRIPE_SECRET_KEY_B
                )

            else:

                selected_stripe_key = (
                    settings.STRIPE_SECRET_KEY_A
                )

            with transaction.atomic():

                order = Order.objects.create(
                    full_name=form.cleaned_data["full_name"],
                    email=form.cleaned_data["email"],
                    address=form.cleaned_data["address"],
                    city=form.cleaned_data["city"],
                    postcode=form.cleaned_data["postcode"],
                    country=form.cleaned_data["country"],
                    total_price=total,
                )

                for item in cart_items:

                    OrderItem.objects.create(
                        order=order,
                        product=item["product"],
                        size=item["size"],
                        quantity=item["quantity"],
                        price=item["product"].price,
                    )

            # PAYPAL

            if payment_method == "paypal":

                return redirect(
                    "paypal_checkout",
                    order_id=order.id,
                )

            # SQUARE

            if payment_method == "square":

                try:

                    square_url = create_square_payment_link(
                        request,
                        order,
                    )

                    return redirect(square_url)

                except Exception:

                    logger.exception(
                        "Square checkout failed"
                    )

                    return render(
                        request,
                        "store/checkout.html",
                        {
                            "form": form,
                            "cart_items": cart_items,
                            "total": total,
                            "error": (
                                "Square checkout is currently unavailable."
                            ),
                        },
                    )

            # STRIPE

            line_items = []

            for item in cart_items:

                product_name = item["product"].name

                if item["size"]:

                    product_name = (
                        f"{product_name} - Size {item['size']}"
                    )

                line_items.append({
                    "price_data": {
                        "currency": "gbp",
                        "product_data": {
                            "name": product_name,
                        },
                        "unit_amount": int(
                            item["product"].price * 100
                        ),
                    },
                    "quantity": item["quantity"],
                })

            try:

                if not selected_stripe_key:
                    raise RuntimeError(
                        "Stripe account is not configured"
                    )

                checkout_session = stripe.checkout.Session.create(
                    api_key=selected_stripe_key,
                    mode="payment",
                    line_items=line_items,
                    success_url=(
                        request.build_absolute_uri(
                            "/checkout/success/"
                        )
                        + "?session_id={CHECKOUT_SESSION_ID}"
                    ),
                    cancel_url=request.build_absolute_uri(
                        "/checkout/"
                    ),
                    customer_email=(
                        form.cleaned_data["email"]
                    ),
                    metadata={
                        "order_id": str(order.id),
                        "customer_name": (
                            form.cleaned_data["full_name"]
                        ),
                    },
                    adaptive_pricing={
                        "enabled": False,
                    },
                )

                order.stripe_session_id = checkout_session.id

                order.save(
                    update_fields=["stripe_session_id"]
                )

                return HttpResponse(
                    status=303,
                    headers={
                        "Location": checkout_session.url,
                    },
                )

            except Exception:

                logger.exception(
                    "Stripe checkout failed for order %s",
                    order.pk,
                )

                return render(
                    request,
                    "store/checkout.html",
                    {
                        "form": form,
                        "cart_items": cart_items,
                        "total": total,
                        "error": (
                            "Unable to start payment. Please try again."
                        ),
                    },
                )

    else:

        form = CheckoutForm()

    return render(
        request,
        "store/checkout.html",
        {
            "form": form,
            "cart_items": cart_items,
            "total": total,
        },
    )


# =========================================================
# STRIPE CHECKOUT SUCCESS
# =========================================================

def checkout_success(request):

    request.session["cart"] = {}
    request.session.modified = True

    return render(
        request,
        "store/checkout_success.html",
    )


# =========================================================
# STRIPE WEBHOOK
# =========================================================

@csrf_exempt
@require_POST
def stripe_webhook(request):

    logger.info("Stripe webhook endpoint hit")

    payload = request.body

    signature = request.META.get(
        "HTTP_STRIPE_SIGNATURE", ""
    )

    if not signature:
        return HttpResponse(status=400)

    webhook_accounts = [
        (
            settings.STRIPE_WEBHOOK_SECRET_A,
            settings.STRIPE_SECRET_KEY_A,
            "A",
        ),
        (
            settings.STRIPE_WEBHOOK_SECRET_B,
            settings.STRIPE_SECRET_KEY_B,
            "B",
        ),
    ]

    event = None
    api_key = None
    account_name = None

    if not any(
        account[0]
        for account in webhook_accounts
    ):

        logger.error(
            "Neither Stripe webhook secret is configured"
        )

        return HttpResponse(status=500)

    # VERIFY STRIPE ACCOUNT

    for webhook_secret, secret_key, name in webhook_accounts:

        if not webhook_secret:
            continue

        try:

            event = stripe.Webhook.construct_event(
                payload,
                signature,
                webhook_secret,
            )

            api_key = secret_key
            account_name = name

            break

        except stripe.error.SignatureVerificationError:

            continue

        except ValueError:

            logger.error("Invalid Stripe webhook payload")

            return HttpResponse(status=400)

    if event is None:

        logger.error(
            "Stripe webhook signature verification failed"
        )

        return HttpResponse(status=400)

    event_type = event["type"]

    logger.info(
        "Verified Stripe account %s event: %s",
        account_name,
        event_type,
    )

    # ONLY PROCESS SUCCESSFUL CHECKOUT EVENTS

    supported_events = (
        "checkout.session.completed",
        "checkout.session.async_payment_succeeded",
    )

    if event_type not in supported_events:
        return HttpResponse(status=200)

    session = event["data"]["object"]

    if session.get("payment_status") != "paid":

        logger.info(
            "Stripe checkout is awaiting payment"
        )

        return HttpResponse(status=200)

    if session.get("mode") != "payment":
        return HttpResponse(status=200)

    metadata = session.get("metadata") or {}

    order_id = metadata.get("order_id")

    if not order_id:

        logger.warning(
            "Stripe checkout has no DEIRA order ID"
        )

        return HttpResponse(status=200)

    try:

        # VERIFY AND UPDATE ORDER

        with transaction.atomic():

            order = Order.objects.select_for_update().get(
                id=int(order_id)
            )

            if order.stripe_session_id != session.get("id"):

                logger.error(
                    "Stripe session mismatch for order %s",
                    order_id,
                )

                return HttpResponse(status=400)

            if session.get("currency") != "gbp":

                logger.error(
                    "Stripe currency mismatch for order %s",
                    order_id,
                )

                return HttpResponse(status=400)

            expected_amount = int(
                order.total_price * 100
            )

            if session.get("amount_total") != expected_amount:

                logger.error(
                    "Stripe amount mismatch for order %s",
                    order_id,
                )

                return HttpResponse(status=400)

            if not order.is_paid:

                order.is_paid = True

                order.save(
                    update_fields=["is_paid"]
                )

                logger.info(
                    "Order %s marked as paid",
                    order_id,
                )

        # SEND EMAIL WITHOUT DUPLICATING IT

        confirm_order_email_once(
            order_id=order.id,
            session=session,
            api_key=api_key,
        )

        logger.info(
            "Stripe webhook processed successfully for order %s",
            order_id,
        )

        return HttpResponse(status=200)

    except Order.DoesNotExist:

        logger.error(
            "Stripe order %s could not be found",
            order_id,
        )

        return HttpResponse(status=500)

    except Exception:

        logger.exception(
            "Stripe webhook processing failed for order %s",
            order_id,
        )

        return HttpResponse(status=500)


# =========================================================
# SQUARE PAYMENT LINK
# =========================================================

def create_square_payment_link(request, order):

    if settings.SQUARE_ENVIRONMENT == "sandbox":

        base_url = (
            "https://connect.squareupsandbox.com"
        )

    else:

        base_url = "https://connect.squareup.com"

    url = f"{base_url}/v2/online-checkout/payment-links"

    headers = {
        "Authorization": (
            f"Bearer {settings.SQUARE_ACCESS_TOKEN}"
        ),
        "Content-Type": "application/json",
        "Square-Version": "2026-05-21",
    }

    line_items = []

    for item in order.items.all():

        name = item.product.name

        if item.size:
            name = f"{name} - Size {item.size}"

        line_items.append({
            "name": name,
            "quantity": str(item.quantity),
            "base_price_money": {
                "amount": int(item.price * 100),
                "currency": "GBP",
            },
        })

    data = {
        "idempotency_key": str(uuid.uuid4()),
        "order": {
            "location_id": settings.SQUARE_LOCATION_ID,
            "reference_id": str(order.id),
            "line_items": line_items,
        },
        "checkout_options": {
            "redirect_url": request.build_absolute_uri(
                f"/square/success/?order_id={order.id}"
            ),
        },
        "pre_populated_data": {
            "buyer_email": order.email,
        },
        "payment_note": f"Order ID: {order.id}",
    }

    response = requests.post(
        url,
        headers=headers,
        json=data,
        timeout=30,
    )

    response.raise_for_status()

    response_data = response.json()

    payment_link = response_data["payment_link"]

    square_orders = request.session.get(
        "square_orders", {}
    )

    square_orders[str(order.id)] = payment_link["order_id"]

    request.session["square_orders"] = square_orders
    request.session.modified = True

    return payment_link["url"]


# =========================================================
# SQUARE SUCCESS
# =========================================================

def square_success(request):

    order_id = request.GET.get("order_id", "")

    square_order_id = request.session.get(
        "square_orders", {}
    ).get(order_id)

    if not square_order_id:
        return HttpResponse(
            "Unable to verify Square payment.",
            status=400,
        )

    order = get_object_or_404(
        Order,
        id=order_id,
    )

    if settings.SQUARE_ENVIRONMENT == "sandbox":

        base_url = (
            "https://connect.squareupsandbox.com"
        )

    else:

        base_url = "https://connect.squareup.com"

    try:

        response = requests.get(
            f"{base_url}/v2/orders/{square_order_id}",
            headers={
                "Authorization": (
                    f"Bearer {settings.SQUARE_ACCESS_TOKEN}"
                ),
                "Square-Version": "2026-05-21",
            },
            timeout=15,
        )

        response.raise_for_status()

        square_order = response.json()["order"]

        total_money = square_order.get(
            "total_money", {}
        )

        if (
            square_order.get("reference_id") != str(order.id)
            or square_order.get("state") != "COMPLETED"
            or total_money.get("currency") != "GBP"
            or total_money.get("amount") != int(
                order.total_price * 100
            )
        ):

            return HttpResponse(
                "Payment confirmation is pending.",
                status=400,
            )

        completed_amount = 0

        for tender in square_order.get("tenders", []):

            payment_id = tender.get("payment_id")

            if not payment_id:
                continue

            payment_response = requests.get(
                f"{base_url}/v2/payments/{payment_id}",
                headers={
                    "Authorization": (
                        f"Bearer {settings.SQUARE_ACCESS_TOKEN}"
                    ),
                    "Square-Version": "2026-05-21",
                },
                timeout=15,
            )

            payment_response.raise_for_status()

            payment = payment_response.json()["payment"]

            amount_money = payment.get("amount_money", {})

            if (
                payment.get("status") == "COMPLETED"
                and payment.get("order_id") == square_order_id
                and amount_money.get("currency") == "GBP"
                and not payment.get("refunded_money", {}).get(
                    "amount", 0
                )
            ):

                completed_amount += amount_money.get(
                    "amount", 0
                )

        if completed_amount != int(order.total_price * 100):

            return HttpResponse(
                "Square payment has not been fully verified.",
                status=400,
            )

        if settings.SQUARE_ENVIRONMENT == "sandbox":

            return HttpResponse(
                "Sandbox payment verified.",
                status=200,
            )

        if not order.is_paid:

            order.is_paid = True

            order.save(update_fields=["is_paid"])

        try:

            confirm_order_email_once(
                order.id,
                payment_method="SQUARE",
            )

        except Exception:

            logger.exception(
                "Square confirmation email failed"
            )

        request.session["cart"] = {}
        request.session.modified = True

        return render(
            request,
            "store/checkout_success.html",
        )

    except Exception:

        logger.exception(
            "Square payment verification failed"
        )

        return HttpResponse(
            "Unable to verify payment right now.",
            status=502,
        )


# =========================================================
# ORDER TRACKING
# =========================================================

def tracking(request):

    return render(
        request,
        "store/tracking.html",
    )


def tracking_result(request):

    order_number = request.GET.get(
        "order", ""
    ).strip().upper()

    order_id = (
        order_number
        .replace("DEIRA", "")
        .replace("DEI", "")
        .replace("#", "")
        .strip()
    )

    try:

        order = Order.objects.get(
            id=int(order_id)
        )

    except (ValueError, Order.DoesNotExist):

        return redirect("tracking")

    return render(
        request,
        "store/tracking_result.html",
        {
            "order": order,
        },
    )


def tracking_result_with_id(request, order_id):

    order = get_object_or_404(
        Order,
        id=order_id,
    )

    return render(
        request,
        "store/tracking_result.html",
        {
            "order": order,
        },
    )


# =========================================================
# DOWNLOAD INVOICE
# =========================================================

def download_invoice(request, order_id):

    # Restrict invoice access until customer ownership
    # verification has been implemented.

    if not request.user.is_authenticated or not request.user.is_staff:

        return HttpResponse(
            "Please contact DEIRA for your invoice.",
            status=403,
        )

    order = get_object_or_404(
        Order,
        id=order_id,
    )

    buffer = BytesIO()

    pdf = canvas.Canvas(
        buffer,
        pagesize=A4,
    )

    width, height = A4

    y = height - 35 * mm

    # TITLE

    pdf.setFont("Helvetica-Bold", 22)

    pdf.drawString(
        25 * mm,
        y,
        "DEIRA INVOICE",
    )

    y -= 18 * mm

    # INVOICE DETAILS

    pdf.setFont("Helvetica", 11)

    pdf.drawString(
        25 * mm,
        y,
        f"Invoice Number: {order.order_number.lower()}",
    )

    y -= 7 * mm

    pdf.drawString(
        25 * mm,
        y,
        f"Order Date: {order.created_at.strftime('%d %B %Y')}",
    )

    y -= 7 * mm

    payment_status = (
        "Paid"
        if order.is_paid
        else "Awaiting Payment"
    )

    pdf.drawString(
        25 * mm,
        y,
        f"Order Status: {payment_status}",
    )

    y -= 18 * mm

    # CUSTOMER DETAILS

    pdf.setFont("Helvetica-Bold", 14)

    pdf.drawString(
        25 * mm,
        y,
        "Customer Details",
    )

    y -= 9 * mm

    pdf.setFont("Helvetica", 11)

    customer_lines = [
        order.full_name,
        order.email,
        order.address,
        f"{order.city}, {order.postcode}",
        order.country,
    ]

    for line in customer_lines:

        pdf.drawString(
            25 * mm,
            y,
            str(line or ""),
        )

        y -= 7 * mm

    y -= 10 * mm

    # ORDER ITEMS

    pdf.setFont("Helvetica-Bold", 14)

    pdf.drawString(
        25 * mm,
        y,
        "Order Items",
    )

    y -= 10 * mm

    pdf.setFont("Helvetica-Bold", 10)

    pdf.drawString(25 * mm, y, "Product")
    pdf.drawString(105 * mm, y, "Size")
    pdf.drawString(130 * mm, y, "Qty")
    pdf.drawString(155 * mm, y, "Price")

    y -= 5 * mm

    pdf.line(25 * mm, y, 185 * mm, y)

    y -= 8 * mm

    pdf.setFont("Helvetica", 10)

    for item in order.items.all():

        if y < 35 * mm:

            pdf.showPage()

            pdf.setFont("Helvetica", 10)

            y = height - 25 * mm

        product_name = item.product.name[:42]

        size = item.size or "-"

        quantity = str(item.quantity)

        price = f"£{item.price}"

        pdf.drawString(25 * mm, y, product_name)
        pdf.drawString(105 * mm, y, size)
        pdf.drawString(130 * mm, y, quantity)
        pdf.drawString(155 * mm, y, price)

        y -= 8 * mm

    if y < 55 * mm:

        pdf.showPage()

        y = height - 25 * mm

    y -= 14 * mm

    pdf.setFont("Helvetica-Bold", 13)

    pdf.drawString(
        25 * mm,
        y,
        f"Total: £{order.total_price}",
    )

    y -= 22 * mm

    pdf.setFont("Helvetica", 11)

    pdf.drawString(
        25 * mm,
        y,
        "Thank you for shopping with DEIRA.",
    )

    pdf.showPage()
    pdf.save()

    buffer.seek(0)

    response = HttpResponse(
        buffer,
        content_type="application/pdf",
    )

    response["Content-Disposition"] = (
        f'attachment; filename="invoice-{order.order_number.lower()}.pdf"'
    )

    return response


# =========================================================
# CANCEL ORDER
# =========================================================

@require_POST
def cancel_order(request, order_id):

    # Staff-only until customer ownership is verified.

    if not request.user.is_authenticated or not request.user.is_staff:

        return HttpResponse(
            "Please contact DEIRA to request cancellation.",
            status=403,
        )

    order = get_object_or_404(
        Order,
        id=order_id,
    )

    if order.status in (
        "Shipped",
        "Delivered",
        "Cancelled",
    ):

        messages.error(
            request,
            "This order cannot be cancelled.",
        )

        return redirect(
            "tracking_result_with_id",
            order_id=order.id,
        )

    if order.is_paid:

        messages.warning(
            request,
            "Review the payment and refund before cancelling this order.",
        )

        return redirect(
            "tracking_result_with_id",
            order_id=order.id,
        )

    order.status = "Cancelled"

    order.save(update_fields=["status"])

    try:

        context = {
            "order": order,
            "order_items": order.items.all(),
            "tracking_url": "https://deira.shop/track-order/",
        }

        html_content = render_to_string(
            "store/emails/order_cancelled.html",
            context,
        )

        text_content = render_to_string(
            "store/emails/order_cancelled.txt",
            context,
        )

        response = requests.post(
            "https://api.resend.com/emails",
            headers={
                "Authorization": (
                    f"Bearer {settings.RESEND_API_KEY}"
                ),
                "Content-Type": "application/json",
                "Idempotency-Key": (
                    f"deira-order-cancelled-{order.pk}"
                ),
            },
            json={
                "from": settings.DEFAULT_FROM_EMAIL,
                "to": [order.email],
                "subject": (
                    f"Your DEIRA order {order.order_number} has been cancelled"
                ),
                "html": html_content,
                "text": text_content,
            },
            timeout=10,
        )

        response.raise_for_status()

        messages.success(
            request,
            "Your order has been cancelled.",
        )

    except Exception:

        logger.exception(
            "Cancellation email failed"
        )

        messages.warning(
            request,
            "Order cancelled, but email delivery failed.",
        )

    return redirect(
        "tracking_result_with_id",
        order_id=order.id,
    )


# =========================================================
# PAYPAL BASE URL
# =========================================================

def get_paypal_base_url():

    if settings.PAYPAL_MODE == "live":

        return "https://api-m.paypal.com"

    return "https://api-m.sandbox.paypal.com"


# =========================================================
# PAYPAL ACCESS TOKEN
# =========================================================

def get_paypal_access_token():

    response = requests.post(
        f"{get_paypal_base_url()}/v1/oauth2/token",
        auth=(
            settings.PAYPAL_CLIENT_ID,
            settings.PAYPAL_CLIENT_SECRET,
        ),
        headers={
            "Accept": "application/json",
        },
        data={
            "grant_type": "client_credentials",
        },
        timeout=15,
    )

    response.raise_for_status()

    return response.json()["access_token"]


# =========================================================
# PAYPAL CHECKOUT
# =========================================================

def paypal_checkout(request, order_id):

    order = get_object_or_404(
        Order,
        id=order_id,
    )

    if order.is_paid:
        return redirect("checkout_success")

    try:

        access_token = get_paypal_access_token()

        data = {
            "intent": "CAPTURE",
            "purchase_units": [
                {
                    "reference_id": str(order.id),
                    "amount": {
                        "currency_code": "GBP",
                        "value": str(order.total_price),
                    },
                },
            ],
            "application_context": {
                "brand_name": "DEIRA",
                "user_action": "PAY_NOW",
                "return_url": request.build_absolute_uri(
                    f"/paypal/success/?order_id={order.id}"
                ),
                "cancel_url": request.build_absolute_uri(
                    f"/paypal/cancel/?order_id={order.id}"
                ),
            },
        }

        response = requests.post(
            f"{get_paypal_base_url()}/v2/checkout/orders",
            headers={
                "Content-Type": "application/json",
                "Authorization": (
                    f"Bearer {access_token}"
                ),
            },
            json=data,
            timeout=30,
        )

        response.raise_for_status()

        paypal_order = response.json()

        order.paypal_order_id = paypal_order["id"]

        order.save(
            update_fields=["paypal_order_id"]
        )

        for link in paypal_order["links"]:

            if link["rel"] == "approve":

                return redirect(link["href"])

    except Exception:

        logger.exception(
            "PayPal checkout failed"
        )

        messages.error(
            request,
            "PayPal checkout is currently unavailable.",
        )

    return redirect("checkout")


# =========================================================
# PAYPAL SUCCESS
# =========================================================

def paypal_success(request):

    order_id = request.GET.get("order_id")

    token = request.GET.get("token")

    if not order_id or not token:

        return HttpResponse(
            "Invalid PayPal payment.",
            status=400,
        )

    order = get_object_or_404(
        Order,
        id=order_id,
    )

    if token != order.paypal_order_id:

        return HttpResponse(
            "PayPal order mismatch.",
            status=400,
        )

    if order.is_paid:

        try:

            confirm_order_email_once(
                order.id,
                payment_method="PAYPAL",
            )

        except Exception:

            logger.exception(
                "PayPal confirmation email failed"
            )

        return redirect("checkout_success")

    try:

        access_token = get_paypal_access_token()

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {access_token}",
        }

        response = requests.get(
            f"{get_paypal_base_url()}/v2/checkout/orders/{token}",
            headers=headers,
            timeout=15,
        )

        response.raise_for_status()

        paypal_order = response.json()

        if paypal_order.get("status") == "APPROVED":

            response = requests.post(
                (
                    f"{get_paypal_base_url()}"
                    f"/v2/checkout/orders/{token}/capture"
                ),
                headers={
                    **headers,
                    "PayPal-Request-Id": (
                        f"deira-capture-{token}"
                    ),
                },
                timeout=30,
            )

            response.raise_for_status()

            paypal_order = response.json()

        if (
            paypal_order.get("id") != token
            or paypal_order.get("status") != "COMPLETED"
        ):

            return HttpResponse(
                "PayPal payment is not completed.",
                status=400,
            )

        purchase_units = paypal_order.get(
            "purchase_units", []
        )

        if len(purchase_units) != 1:

            return HttpResponse(
                "Unexpected PayPal payment.",
                status=400,
            )

        unit = purchase_units[0]

        if unit.get("reference_id") != str(order.id):

            return HttpResponse(
                "PayPal order reference mismatch.",
                status=400,
            )

        captures = unit.get(
            "payments", {}
        ).get("captures", [])

        if len(captures) != 1:

            return HttpResponse(
                "Unable to verify PayPal capture.",
                status=400,
            )

        capture = captures[0]

        amount = capture.get("amount", {})

        if (
            capture.get("status") != "COMPLETED"
            or amount.get("currency_code") != "GBP"
            or Decimal(amount.get("value", "0")) != order.total_price
        ):

            return HttpResponse(
                "PayPal payment amount mismatch.",
                status=400,
            )

        if settings.PAYPAL_MODE != "live":

            return HttpResponse(
                "Sandbox payment verified.",
                status=200,
            )

        with transaction.atomic():

            order = Order.objects.select_for_update().get(
                pk=order.id
            )

            order.is_paid = True

            order.paypal_capture_id = capture["id"]

            order.save(
                update_fields=[
                    "is_paid",
                    "paypal_capture_id",
                ]
            )

        try:

            confirm_order_email_once(
                order.id,
                payment_method="PAYPAL",
            )

        except Exception:

            logger.exception(
                "PayPal confirmation email failed"
            )

        request.session["cart"] = {}
        request.session.modified = True

        return render(
            request,
            "store/checkout_success.html",
        )

    except Exception:

        logger.exception(
            "PayPal payment verification failed"
        )

        return HttpResponse(
            "Unable to verify PayPal payment right now.",
            status=502,
        )


# =========================================================
# PAYPAL CANCEL
# =========================================================

def paypal_cancel(request):

    return redirect("checkout")