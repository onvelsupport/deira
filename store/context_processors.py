def cart_count(request):
    cart = request.session.get('cart', {})
    count = sum(item['quantity'] for item in cart.values())
    return {'cart_count': count}

from django.conf import settings


def address_autocomplete(request):
    return {
        "GEOAPIFY_API_KEY": getattr(
            settings, "GEOAPIFY_API_KEY", ""
        )
    }