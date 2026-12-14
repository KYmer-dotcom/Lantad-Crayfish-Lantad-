"""
Template views for Sales module
"""
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Sum, Count, Q, Case, When, Value, IntegerField, Prefetch, F, Max
from django.core.paginator import Paginator
from django.http import JsonResponse, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django import forms
from decimal import Decimal
import datetime
import json
import re
from apps.accounts.access import is_customer, get_customer_profile, is_owner, is_rider, get_rider_profile, get_accessible_ponds
from apps.accounts.models import User
from .models import Customer, Product, SalesOrder, Delivery, Rider, PaymentSetting, InputLog



GUEST_CUSTOMER_SESSION_KEY = 'guest_customer_profile'
WHOLESALE_MIN_QTY_KG = Decimal('50')


def _resolve_customer_profile(request):
    if request.user.is_authenticated and is_customer(request.user):
        customer = get_customer_profile(request.user)
        if customer:
            return customer, False
    if request.user.is_authenticated:
        customer = Customer.objects.filter(user=request.user).first()
        if customer:
            return customer, False
    return None, True


def _ensure_sales_owner(request):
    if is_customer(request.user):
        return redirect('sales:customer_portal')
    if is_rider(request.user):
        return redirect('sales:rider_portal')
    if not is_owner(request.user):
        messages.error(request, 'Only owner accounts can access this section.')
        return redirect('dashboard')
    return None


class CustomerForm(forms.ModelForm):
    class Meta:
        model = Customer
        fields = ['name', 'customer_type', 'contact_person', 'phone', 'email', 'address', 'credit_limit', 'notes']
        widgets = {
            'name': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'placeholder': 'Customer name'
            }),
            'customer_type': forms.Select(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent'
            }),
            'contact_person': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'placeholder': 'Contact person (optional)'
            }),
            'phone': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'placeholder': 'Phone number'
            }),
            'email': forms.EmailInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'placeholder': 'Email (optional)'
            }),
            'address': forms.Textarea(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'rows': 2,
                'placeholder': 'Address'
            }),
            'credit_limit': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'placeholder': 'Credit limit (₱)',
                'step': '0.01'
            }),
            'notes': forms.Textarea(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'rows': 2,
                'placeholder': 'Notes (optional)'
            }),
        }


class SalesOrderForm(forms.ModelForm):
    class Meta:
        model = SalesOrder
        fields = ['customer', 'product', 'order_type', 'order_date', 'quantity_kg', 'price_per_kg', 'discount',
                  'status', 'payment_status', 'delivery_address', 'notes']
        widgets = {
            'customer': forms.Select(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'id': 'order_customer'
            }),
            'product': forms.Select(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'id': 'order_product'
            }),
            'order_type': forms.Select(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent'
            }),
            'order_date': forms.DateInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'type': 'date'
            }),
            'quantity_kg': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'placeholder': 'Quantity (kg)',
                'step': '0.01',
                'id': 'order_quantity',
                'oninput': 'calculateTotal()'
            }),
            'price_per_kg': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'placeholder': 'Price per kg (₱)',
                'step': '0.01',
                'id': 'order_price',
                'oninput': 'calculateTotal()'
            }),
            'discount': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'placeholder': 'Discount (₱)',
                'step': '0.01',
                'id': 'order_discount',
                'oninput': 'calculateTotal()'
            }),
            'status': forms.Select(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent'
            }),
            'payment_status': forms.Select(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent'
            }),
            'delivery_address': forms.Textarea(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'rows': 2,
                'placeholder': 'Delivery address (optional)'
            }),
            'notes': forms.Textarea(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'rows': 2,
                'placeholder': 'Notes (optional)'
            }),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        self.fields['product'].queryset = Product.objects.filter(is_active=True)


def generate_order_number():
    """Generate unique order number"""
    import datetime
    import re
    today = datetime.date.today()
    prefix = f"SO-{today.strftime('%Y%m%d')}"
    existing_numbers = SalesOrder.all_objects.filter(
        order_number__startswith=prefix
    ).values_list('order_number', flat=True)
    
    max_seq = 0
    for num in existing_numbers:
        if num:
            match = re.search(r'(\d+)$', str(num))
            if match:
                try:
                    seq = int(match.group(1))
                    if seq > max_seq:
                        max_seq = seq
                except ValueError:
                    pass
    
    next_seq = max_seq + 1
    candidate = f"{prefix}-{next_seq:04d}"
    while SalesOrder.all_objects.filter(order_number=candidate).exists():
        next_seq += 1
        candidate = f"{prefix}-{next_seq:04d}"
    return candidate


def _resolve_customer_profile(request):
    if request.user.is_authenticated and is_customer(request.user):
        customer = get_customer_profile(request.user)
        if customer:
            return customer, False
    return None, True


@login_required
def sales_list(request):
    """List all customers and sales orders with summary stats"""
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response
    all_orders = SalesOrder.objects.select_related('customer', 'product').all()
    
    # Auto-create Delivery records for any existing delivery SalesOrders that don't have one
    delivery_orders = all_orders.exclude(delivery_address__iexact='pickup').filter(deliveries__isnull=True)
    for ord_obj in delivery_orders:
        if ord_obj.status in [SalesOrder.Status.DELIVERED, SalesOrder.Status.COMPLETED]:
            deliv_status = Delivery.Status.DELIVERED
            deliv_date = ord_obj.order_date
        elif ord_obj.status == SalesOrder.Status.CANCELLED:
            deliv_status = Delivery.Status.CANCELLED
            deliv_date = None
        elif ord_obj.status == SalesOrder.Status.SHIPPED:
            deliv_status = Delivery.Status.IN_TRANSIT
            deliv_date = None
        else:
            deliv_status = Delivery.Status.SCHEDULED
            deliv_date = None

        owner_approver = ord_obj.created_by if (ord_obj.created_by and getattr(ord_obj.created_by, 'role', '') == 'owner') else User.objects.filter(role='owner').first()
        Delivery.objects.create(
            order=ord_obj,
            scheduled_date=ord_obj.order_date,
            delivered_date=deliv_date,
            delivery_location=ord_obj.delivery_address or ord_obj.customer.address or "Customer Address",
            quantity_kg=ord_obj.quantity_kg,
            status=deliv_status,
            created_by=owner_approver
        )
        
    products = Product.objects.filter(is_active=True).select_related('species', 'pond')
    deliveries = Delivery.objects.select_related('order', 'created_by').all()
    active_orders_prefetch = Prefetch(
        'orders',
        queryset=SalesOrder.objects.all().select_related('product').order_by('-order_date', '-created_at')
    )
    customers = Customer.objects.filter(orders__isnull=False).annotate(
        active_total=Sum('orders__total_amount')
    ).prefetch_related(active_orders_prefetch).distinct().order_by('name')

    
    # Summary stats & completed paid transactions ledger
    completed_paid_orders_qs = all_orders.filter(
        status__in=[SalesOrder.Status.COMPLETED, SalesOrder.Status.DELIVERED],
        payment_status=SalesOrder.PaymentStatus.PAID
    ).exclude(status=SalesOrder.Status.CANCELLED).order_by('-order_date', '-id')

    completed_paid_orders = list(completed_paid_orders_qs)
    customer_ids = {o.customer_id for o in completed_paid_orders if o.customer_id}
    all_customer_orders = list(
        SalesOrder.objects.filter(customer_id__in=customer_ids)
        .select_related('product', 'product__species')
        .order_by('-order_date', '-created_at')
    )

    seen_order_ids = set()
    deduped_orders = []

    for o in completed_paid_orders:
        if o.id in seen_order_ids:
            continue

        siblings = []
        for other in all_customer_orders:
            if other.customer_id != o.customer_id:
                continue
            if other.id == o.id:
                siblings.append(other)
                continue

            has_same_session = False
            if o.notes and 'Session #' in o.notes and other.notes and 'Session #' in other.notes:
                try:
                    s1 = o.notes.split('Session #')[1].split(')')[0].strip()
                    s2 = other.notes.split('Session #')[1].split(')')[0].strip()
                    if s1 and s2 and s1 == s2:
                        has_same_session = True
                except Exception:
                    pass

            time_diff = abs((o.created_at - other.created_at).total_seconds()) if (o.created_at and other.created_at) else 9999
            updated_diff = abs((o.updated_at - other.updated_at).total_seconds()) if (o.updated_at and other.updated_at) else 9999
            is_same_time_batch = (
                (time_diff <= 300 or updated_diff <= 60) and 
                (o.delivery_address or '').strip().upper() == (other.delivery_address or '').strip().upper() and
                o.order_date == other.order_date
            )
            is_same_order_number = bool(o.order_number and other.order_number and o.order_number == other.order_number)

            if has_same_session or is_same_time_batch or is_same_order_number:
                siblings.append(other)

        if not siblings:
            siblings = [o]

        for s in siblings:
            seen_order_ids.add(s.id)

        o.ordered_items = siblings
        names = {item.product.name.strip().lower() for item in siblings if item.product and item.product.name}
        o.product_types_count = len(names) or (1 if o.product_id else 0)
        o.order_total_amount = sum((s.total_amount for s in siblings if s.total_amount), Decimal('0')) or o.total_amount
        deduped_orders.append(o)

    total_orders = len(deduped_orders)
    total_revenue = sum((o.order_total_amount for o in deduped_orders), Decimal('0'))
    pending_orders = SalesOrder.objects.filter(status=SalesOrder.Status.PENDING).count()
    
    # Filter to show only active Pickup orders
    pickup_orders = all_orders.filter(delivery_address__iexact='pickup').exclude(status__in=[SalesOrder.Status.COMPLETED, SalesOrder.Status.DELIVERED, SalesOrder.Status.CANCELLED])
    
    context = {
        'orders': pickup_orders,
        'all_orders': deduped_orders,
        'products': products,
        'deliveries': deliveries,
        'customers': customers,
        'product_form': ProductForm(user=request.user),
        'order_form': SalesOrderForm(user=request.user, initial={'order_date': datetime.date.today(), 'discount': 0}),
        'delivery_form': DeliveryForm(user=request.user),
        'total_orders': total_orders,
        'total_revenue': total_revenue,
        'pending_orders': pending_orders,
    }
    return render(request, 'sales_management/list.html', context)


@login_required
def sales_orders_page(request):
    """Dedicated admin page for active orders management."""
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response

    # Active orders in pipeline (exclude completed, delivered, cancelled)
    active_statuses = [
        SalesOrder.Status.PENDING,
        SalesOrder.Status.CONFIRMED,
        SalesOrder.Status.PROCESSING,
        SalesOrder.Status.SHIPPED,
    ]

    active_orders = SalesOrder.objects.filter(status__in=active_statuses).select_related('customer', 'product')
    active_orders_prefetch = Prefetch(
        'orders',
        queryset=SalesOrder.objects.filter(status__in=active_statuses).select_related('product').order_by('-created_at', '-id', '-order_date')
    )
    active_order_filter = Q(orders__status__in=active_statuses, orders__is_deleted=False)
    customers = Customer.objects.filter(
        orders__status__in=active_statuses,
        orders__is_deleted=False,
    ).annotate(
        active_total=Sum('orders__total_amount', filter=active_order_filter),
        latest_order_time=Max('orders__created_at', filter=active_order_filter),
        latest_order_id=Max('orders__id', filter=active_order_filter),
    ).prefetch_related(active_orders_prefetch).distinct().order_by(
        F('latest_order_time').desc(nulls_last=True),
        F('latest_order_id').desc(nulls_last=True),
        '-created_at'
    )

    total_active_orders = active_orders.count()
    pending_orders = active_orders.filter(status=SalesOrder.Status.PENDING).count()
    total_active_revenue = active_orders.aggregate(total=Sum('total_amount'))['total'] or Decimal('0')

    from apps.sales.models import PaymentSetting
    payment_settings = PaymentSetting.get_settings()

    context = {
        'customers': customers,
        'total_orders': total_active_orders,
        'pending_orders': pending_orders,
        'total_revenue': total_active_revenue,
        'payment_settings': payment_settings,
    }
    return render(request, 'sales_management/orders.html', context)


@login_required
def payment_settings_update(request):
    """Update owner GCash payment destination and payment settings."""
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response

    if request.method == 'POST':
        from apps.sales.models import PaymentSetting
        settings_obj = PaymentSetting.get_settings()
        settings_obj.gcash_name = request.POST.get('gcash_name', '').strip() or "SILAY SUPERWORM & CRAYFISH"
        settings_obj.gcash_number = request.POST.get('gcash_number', '').strip() or "09171234567"
        settings_obj.is_gcash_enabled = (request.POST.get('is_gcash_enabled') == 'on' or request.POST.get('is_gcash_enabled') == 'true')
        settings_obj.is_cod_enabled = (request.POST.get('is_cod_enabled') == 'on' or request.POST.get('is_cod_enabled') == 'true')
        if 'paymongo_secret_key' in request.POST:
            settings_obj.paymongo_secret_key = request.POST.get('paymongo_secret_key', '').strip()
        if 'paymongo_public_key' in request.POST:
            settings_obj.paymongo_public_key = request.POST.get('paymongo_public_key', '').strip()

        if 'gcash_qr_image' in request.FILES:
            settings_obj.gcash_qr_image = request.FILES['gcash_qr_image']

        settings_obj.save()
        messages.success(request, f'Payment settings saved! GCash payments configured.')

        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            from django.http import JsonResponse
            return JsonResponse({'success': True, 'gcash_number': settings_obj.gcash_number, 'gcash_name': settings_obj.gcash_name})

    return redirect('sales:orders_admin')



@login_required
def order_edit_admin(request, order_id):
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response

    order = get_object_or_404(
        SalesOrder.objects.filter(Q(created_by__isnull=True) | Q(created_by__role=User.Role.CUSTOMER)),
        pk=order_id,
    )
    if request.method == 'POST':
        form = SalesOrderForm(request.POST, instance=order, user=request.user)
        if form.is_valid():
            updated_order = form.save(commit=False)
            updated_order.total_amount = (
                (updated_order.quantity_kg * updated_order.price_per_kg) - updated_order.discount
            )
            updated_order.save()
            messages.success(request, f'Order "{updated_order.order_number}" updated successfully.')
            return redirect('sales:orders_admin')
    else:
        form = SalesOrderForm(instance=order, user=request.user)

    return render(request, 'sales_management/order_form_page.html', {
        'form': form,
        'page_title': f'Edit Order {order.order_number}',
        'submit_label': 'Save Changes',
    })


@login_required
def order_delete_admin(request, order_id):
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response

    order = get_object_or_404(
        SalesOrder.objects.filter(Q(created_by__isnull=True) | Q(created_by__role=User.Role.CUSTOMER)),
        pk=order_id,
    )
    if request.method == 'POST':
        order_number = order.order_number
        cust_name = order.customer.name if order.customer else 'Customer'
        InputLog.log(
            user=request.user,
            action=InputLog.Action.DELETED,
            module='Sales Orders',
            target_entity=f'Order #{order_number}',
            details=f'Deleted customer sales order for {cust_name} ({order.quantity_kg} kg • ₱{order.total_amount:,.2f})'
        )
        order.soft_delete(user=request.user)
        messages.success(request, f'Order "{order_number}" moved to Bin. You can restore it anytime from Bin.')
    return redirect('sales:orders_admin')


@login_required
def order_delete(request, order_id):
    """Delete a sales order from any page and redirect back"""
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response
    order = get_object_or_404(SalesOrder, pk=order_id)
    if request.method == 'POST':
        order_number = order.order_number
        cust_name = order.customer.name if order.customer else 'Customer'
        InputLog.log(
            user=request.user,
            action=InputLog.Action.DELETED,
            module='Sales Orders',
            target_entity=f'Order #{order_number}',
            details=f'Deleted sales order for {cust_name} ({order.quantity_kg} kg • ₱{order.total_amount:,.2f})'
        )
        order.soft_delete(user=request.user)
        messages.success(request, f'Order "{order_number}" moved to Bin. You can restore it anytime from Bin.')
    referer = request.META.get('HTTP_REFERER')
    if referer:
        return redirect(referer)
    return redirect('sales:list')


@login_required
def customer_create(request):
    """Create a new customer"""
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response
    if request.method == 'POST':
        form = CustomerForm(request.POST)
        if form.is_valid():
            customer = form.save()
            InputLog.log(
                user=request.user,
                action=InputLog.Action.ADDED,
                module='Customer Registry',
                target_entity=f'Customer: {customer.name}',
                details=f'Admin added new customer profile for "{customer.name}" (Phone: {customer.phone or "None"} • Type: {customer.get_customer_type_display()})'
            )
            messages.success(request, f'Customer "{customer.name}" created successfully!')
            
            if request.htmx:
                customers = Customer.objects.filter(is_active=True).annotate(
                    total_purchases_amount=Sum('orders__total_amount', filter=~Q(orders__status='cancelled'))
                )
                return render(request, 'sales_management/partials/customers_table.html', {'customers': customers})
            
            return redirect('sales:list')
    else:
        form = CustomerForm()
    
    if request.htmx:
        return render(request, 'sales_management/partials/customer_form.html', {'form': form})
    
    return redirect('sales:list')


@login_required
def customer_delete(request, customer_id):
    """Delete a customer"""
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response
    customer = get_object_or_404(Customer, pk=customer_id)
    if request.method == 'POST':
        name = customer.name
        InputLog.log(
            user=request.user,
            action=InputLog.Action.DELETED,
            module='Customer Registry',
            target_entity=f'Customer: {name}',
            details=f'Admin deleted customer profile "{name}"'
        )
        customer.delete()
        messages.success(request, f'Customer "{name}" deleted successfully!')
    return redirect('sales:list')


@login_required
def order_create(request):
    """Create a new sales order"""
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response
    if request.method == 'POST':
        form = SalesOrderForm(request.POST, user=request.user)
        if form.is_valid():
            order = form.save(commit=False)
            order.order_number = generate_order_number()
            order.total_amount = (order.quantity_kg * order.price_per_kg) - order.discount
            order.created_by = request.user
            order.save()

            prod_name = order.product.name if order.product else "Stock Item"
            InputLog.log(
                user=request.user,
                action=InputLog.Action.ADDED,
                module='Sales Orders',
                target_entity=f'Order #{order.order_number}',
                details=f'Admin created order #{order.order_number} for {order.customer.name} ({prod_name} • {order.quantity_kg} kg @ ₱{order.total_amount:,.2f})'
            )
            
            if order.delivery_address and order.delivery_address.lower() != 'pickup':
                deliv = Delivery.objects.create(
                    order=order,
                    scheduled_date=order.order_date,
                    delivery_location=order.delivery_address,
                    quantity_kg=order.quantity_kg,
                    created_by=request.user
                )
                InputLog.log(
                    user=request.user,
                    action=InputLog.Action.ADDED,
                    module='Delivery Dispatch',
                    target_entity=f'Dispatch #{order.order_number}',
                    details=f'Admin scheduled delivery drop-off to {order.delivery_address}'
                )
                
            messages.success(request, f'Order "{order.order_number}" created successfully!')
            
            if request.htmx:
                orders = SalesOrder.objects.select_related('customer', 'product').all()
            
            return redirect('sales:list')
    else:
        form = SalesOrderForm(user=request.user)
    
    if request.htmx:
        return render(request, 'sales_management/partials/order_form.html', {'form': form})
    
    return redirect('sales:list')


@login_required
def order_status_update(request, order_id):
    """Update order status and handle dispatch approvals"""
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response
    order = get_object_or_404(SalesOrder, pk=order_id)

    if request.method == 'POST':
        status = request.POST.get('status')
        valid_statuses = [choice[0] for choice in SalesOrder.Status.choices]
        if status in valid_statuses:
            prev_status = order.status
            order.status = status
            if status in [SalesOrder.Status.DELIVERED, SalesOrder.Status.COMPLETED] and not order.delivery_date:
                order.delivery_date = datetime.date.today()
            order.save()

            # Automatically synchronize Delivery dispatch record if delivery is requested
            if status in [SalesOrder.Status.CONFIRMED, SalesOrder.Status.SHIPPED, SalesOrder.Status.PROCESSING] and (order.delivery_address or '').upper() != 'PICKUP':
                existing_delivery = Delivery.objects.filter(order=order).first()
                if not existing_delivery:
                    Delivery.objects.create(
                        order=order,
                        quantity_kg=order.quantity_kg,
                        delivery_location=order.delivery_address or (order.customer.address if order.customer else ''),
                        scheduled_date=datetime.date.today(),
                        status=Delivery.Status.SCHEDULED,
                        created_by=request.user if getattr(request.user, 'role', '') == 'owner' else User.objects.filter(role='owner').first()
                    )
                elif existing_delivery.status == Delivery.Status.SCHEDULED:
                    existing_delivery.scheduled_date = datetime.date.today()
                    existing_delivery.save()

            # Record audit trail in InputLog
            is_approved = status in [SalesOrder.Status.CONFIRMED, SalesOrder.Status.SHIPPED]
            action_type = InputLog.Action.ADDED if is_approved else InputLog.Action.UPDATED
            cust_name = order.customer.name if order.customer else 'Customer'
            action_tag = 'DISPATCH APPROVED' if status in [SalesOrder.Status.CONFIRMED, SalesOrder.Status.SHIPPED] else f'STATUS {status.upper()}'
            InputLog.log(
                user=request.user,
                action=action_type,
                module='Sales Orders',
                target_entity=f'Order #{order.order_number}',
                details=f'{action_tag}: Admin updated order #{order.order_number} for {cust_name} ({order.quantity_kg} kg) from {prev_status.upper()} to {status.upper()}'
            )

            messages.success(request, f'Order "{order.order_number}" updated to {order.get_status_display()} successfully!')

        if request.htmx:
            orders = SalesOrder.objects.select_related('customer', 'product').all()

    referer = request.META.get('HTTP_REFERER')
    if referer:
        return redirect(referer)
    return redirect('sales:list')


@login_required
def order_payment_update(request, order_id):
    """Update order payment status and receipt image"""
    order = get_object_or_404(SalesOrder, pk=order_id)
    user = request.user
    if not (user.is_superuser or is_owner(user) or user.is_staff or getattr(user, 'role', '') in ['owner', 'admin', 'staff']):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Only owner/admin accounts can update payment records.")

    if request.method == 'POST':
        payment_status = request.POST.get('payment_status')
        valid_statuses = [choice[0] for choice in SalesOrder.PaymentStatus.choices]
        receipt_bytes = request.FILES['receipt_image'].read() if 'receipt_image' in request.FILES else None

        active_statuses = [
            SalesOrder.Status.PENDING,
            SalesOrder.Status.CONFIRMED,
            SalesOrder.Status.PROCESSING,
            SalesOrder.Status.SHIPPED,
        ]
        if order.customer_id and order.status in active_statuses:
            target_orders = list(
                SalesOrder.objects.filter(
                    customer_id=order.customer_id,
                    status__in=active_statuses,
                )
            )
            if order not in target_orders:
                target_orders.append(order)
        else:
            target_orders = [order]

        for target_order in target_orders:
            if payment_status in valid_statuses:
                target_order.payment_status = payment_status
                if payment_status == 'paid':
                    target_order.status = SalesOrder.Status.COMPLETED
            if receipt_bytes is not None:
                target_order.receipt_image = receipt_bytes
            target_order.save()

        messages.success(request, f'Payment status for order "{order.order_number}" updated successfully!')

    referer = request.META.get('HTTP_REFERER')
    if referer:
        return redirect(referer)
    return redirect('sales:list')


def order_receipt_view(request, order_id):
    """Serve the raw receipt image from the database with auto MIME detection and safe access"""
    order = get_object_or_404(SalesOrder, pk=order_id)
    customer, _ = _resolve_customer_profile(request)
    
    user = request.user
    is_authorized = (
        (user.is_authenticated and (
            user.is_superuser or 
            is_owner(user) or 
            user.is_staff or 
            getattr(user, 'role', '') in ['owner', 'admin', 'staff'] or
            (hasattr(order, 'customer') and order.customer and order.customer.user == user) or
            order.deliveries.filter(rider__user=user).exists()
        )) or
        (customer and order.customer == customer)
    )
    if not is_authorized:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You do not have permission to view this receipt.")
        
    if not order.receipt_image:
        from django.http import Http404
        raise Http404("No receipt image found for this order.")
        
    raw_data = order.receipt_image
    if isinstance(raw_data, memoryview):
        raw_data = raw_data.tobytes()
    elif isinstance(raw_data, str):
        import base64
        if raw_data.startswith('data:'):
            try:
                header, encoded = raw_data.split(',', 1)
                raw_data = base64.b64decode(encoded)
            except Exception:
                raw_data = raw_data.encode('utf-8')
        else:
            try:
                raw_data = base64.b64decode(raw_data)
            except Exception:
                raw_data = raw_data.encode('utf-8')
    elif isinstance(raw_data, (bytes, bytearray)):
        raw_data = bytes(raw_data)
    else:
        try:
            raw_data = bytes(raw_data)
        except Exception:
            raw_data = str(raw_data).encode('utf-8')

    content_type = 'image/jpeg'
    if raw_data.startswith(b'\x89PNG'):
        content_type = 'image/png'
    elif raw_data.startswith(b'GIF8'):
        content_type = 'image/gif'
    elif raw_data.startswith(b'RIFF') and b'WEBP' in raw_data[:16]:
        content_type = 'image/webp'
    elif raw_data.startswith(b'%PDF'):
        content_type = 'application/pdf'
    elif raw_data.startswith(b'<svg') or b'<svg' in raw_data[:64]:
        content_type = 'image/svg+xml'

    from django.http import HttpResponse
    response = HttpResponse(raw_data, content_type=content_type)
    ext = content_type.split('/')[-1].replace('svg+xml', 'svg')
    response['Content-Disposition'] = f'inline; filename="receipt_{order.order_number}.{ext}"'
    return response


@csrf_exempt
def customer_order_upload_receipt(request, order_id):
    """Allow customer to upload or update receipt image proof for their order."""
    customer, needs_login = _resolve_customer_profile(request)
    if not customer and not (request.user.is_authenticated and (request.user.is_superuser or is_owner(request.user))):
        return JsonResponse({'success': False, 'error': 'Unauthorized. Please log in.'}, status=401)
    
    if customer:
        order = get_object_or_404(SalesOrder, pk=order_id, customer=customer)
    else:
        order = get_object_or_404(SalesOrder, pk=order_id)
        
    if request.method == 'POST' and 'receipt_image' in request.FILES:
        file = request.FILES['receipt_image']
        order.receipt_image = file.read()
        order.save(update_fields=['receipt_image'])
        from django.urls import reverse
        return JsonResponse({'success': True, 'receipt_url': reverse('sales:order_receipt_view', args=[order.id])})
    
    return JsonResponse({'success': False, 'error': 'No file uploaded'}, status=400)


class ProductForm(forms.ModelForm):
    class Meta:
        model = Product
        fields = ['name', 'species', 'pond', 'category', 'accent_color', 'icon', 'unit_type', 'quantity_kg', 'reorder_level_kg', 'unit_price', 'price_per_kg', 'pieces_per_kg', 'is_active', 'notes']
        widgets = {
            'name': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'placeholder': 'Product name'
            }),
            'species': forms.Select(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent'
            }),
            'pond': forms.Select(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent'
            }),
            'category': forms.Select(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent'
            }),
            'unit_type': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'placeholder': 'e.g. Packs, pcs, kg, tubs'
            }),
            'quantity_kg': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'step': '0.01'
            }),
            'reorder_level_kg': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'step': '0.01'
            }),
            'unit_price': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'step': '0.01',
                'placeholder': 'Price per pc'
            }),
            'price_per_kg': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'step': '0.01',
                'placeholder': 'Price per unit'
            }),
            'pieces_per_kg': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'step': '0.01',
                'placeholder': 'Pieces / items per unit'
            }),
            'notes': forms.Textarea(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'rows': 2
            }),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        if user:
            self.fields['pond'].queryset = get_accessible_ponds(user)


class RiderForm(forms.ModelForm):
    vehicle_type = forms.CharField(
        required=False,
        max_length=50,
        widget=forms.TextInput(attrs={
            'class': 'w-full rounded-lg border border-white/10 bg-black/40 px-4 py-2.5 text-sm text-stone-100 placeholder-[#a0ac96] focus:border-[#cca43b] focus:outline-none focus:ring-1 focus:ring-[#cca43b]',
            'placeholder': 'e.g. Motorcycle, Tricycle, Delivery Van',
            'autocomplete': 'off'
        })
    )

    class Meta:
        model = Rider
        fields = ['name', 'phone', 'address', 'vehicle_type', 'plate_number', 'license_evidence', 'notes']
        widgets = {
            'name': forms.TextInput(attrs={
                'class': 'w-full rounded-lg border border-white/10 bg-black/40 px-4 py-2.5 text-sm text-stone-100 placeholder-[#a0ac96] focus:border-[#cca43b] focus:outline-none focus:ring-1 focus:ring-[#cca43b]',
                'placeholder': 'Rider full name',
                'autocomplete': 'off'
            }),
            'phone': forms.TextInput(attrs={
                'class': 'w-full rounded-lg border border-white/10 bg-black/40 px-4 py-2.5 text-sm text-stone-100 placeholder-[#a0ac96] focus:border-[#cca43b] focus:outline-none focus:ring-1 focus:ring-[#cca43b]',
                'placeholder': 'e.g. 09123456789',
                'maxlength': '11',
                'inputmode': 'numeric',
                'pattern': '[0-9]{11}',
                'oninput': "this.value = this.value.replace(/[^0-9]/g, '').slice(0, 11);",
                'autocomplete': 'off'
            }),
            'address': forms.TextInput(attrs={
                'class': 'w-full rounded-lg border border-white/10 bg-black/40 px-4 py-2.5 text-sm text-stone-100 placeholder-[#a0ac96] focus:border-[#cca43b] focus:outline-none focus:ring-1 focus:ring-[#cca43b]',
                'placeholder': 'Home / Residential address',
                'autocomplete': 'off'
            }),
            'vehicle_type': forms.TextInput(attrs={
                'class': 'w-full rounded-lg border border-white/10 bg-black/40 px-4 py-2.5 text-sm text-stone-100 placeholder-[#a0ac96] focus:border-[#cca43b] focus:outline-none focus:ring-1 focus:ring-[#cca43b]',
                'placeholder': 'e.g. Motorcycle, Tricycle, Delivery Van',
                'autocomplete': 'off'
            }),
            'plate_number': forms.TextInput(attrs={
                'class': 'w-full rounded-lg border border-white/10 bg-black/40 px-4 py-2.5 text-sm text-stone-100 placeholder-[#a0ac96] focus:border-[#cca43b] focus:outline-none focus:ring-1 focus:ring-[#cca43b] uppercase',
                'placeholder': 'Plate / Vehicle ID',
                'style': 'text-transform: uppercase;',
                'oninput': 'this.value = this.value.toUpperCase();',
                'autocomplete': 'off'
            }),
            'license_evidence': forms.FileInput(attrs={
                'class': 'w-full rounded-lg border border-white/10 bg-black/40 px-4 py-2.5 text-sm text-stone-300 file:mr-4 file:py-1.5 file:px-3 file:rounded-lg file:border-0 file:text-xs file:font-bold file:bg-[#cca43b]/20 file:text-[#cca43b] hover:file:bg-[#cca43b]/30 file:transition-colors cursor-pointer',
                'accept': 'image/*'
            }),
            'notes': forms.Textarea(attrs={
                'class': 'w-full rounded-lg border border-white/10 bg-black/40 px-4 py-2.5 text-sm text-stone-100 placeholder-[#a0ac96] focus:border-[#cca43b] focus:outline-none focus:ring-1 focus:ring-[#cca43b]',
                'rows': 2,
                'placeholder': 'Additional rider notes, assigned coverage areas, or details...'
            }),
        }

    def clean_phone(self):
        phone = self.cleaned_data.get('phone', '')
        digits = re.sub(r'\D', '', phone)
        if len(digits) > 11:
            digits = digits[:11]
        if len(digits) != 11:
            raise forms.ValidationError('Phone number must be 11 digits (e.g. 09123456789).')
        return digits

    def clean_vehicle_type(self):
        vt = (self.cleaned_data.get('vehicle_type') or '').strip()
        return vt or 'Motorcycle'

    def clean_plate_number(self):
        plate = self.cleaned_data.get('plate_number', '')
        return plate.strip().upper()


class DeliveryForm(forms.ModelForm):
    class Meta:
        model = Delivery
        fields = ['order', 'rider', 'scheduled_date', 'delivered_date', 'delivery_location', 'quantity_kg', 'status', 'notes']
        widgets = {
            'order': forms.Select(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent'
            }),
            'rider': forms.Select(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent'
            }),
            'scheduled_date': forms.DateInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'type': 'date'
            }),
            'delivered_date': forms.DateInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'type': 'date'
            }),
            'delivery_location': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'placeholder': 'Delivery location'
            }),
            'quantity_kg': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'step': '0.01'
            }),
            'status': forms.Select(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent'
            }),
            'notes': forms.Textarea(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'rows': 2
            }),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        super().__init__(*args, **kwargs)
        self.fields['rider'].queryset = Rider.objects.filter(is_active=True).order_by('name')
        self.fields['rider'].required = False


class CustomerOrderForm(forms.ModelForm):
    class Meta:
        model = SalesOrder
        fields = ['product', 'quantity_kg', 'delivery_address', 'notes']
        widgets = {
            'product': forms.Select(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent'
            }),
            'quantity_kg': forms.NumberInput(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'step': '0.01'
            }),
            'delivery_address': forms.Textarea(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'rows': 2,
                'placeholder': 'Delivery address'
            }),
            'notes': forms.Textarea(attrs={
                'class': 'w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'rows': 2
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        products = Product.objects.filter(is_active=True, quantity_kg__gt=0).select_related('species')
        self.fields['product'].queryset = products
        self.fields['product'].label_from_instance = (
            lambda product: (
                f"{product.name} | {product.get_category_display()} | "
                f"{product.species.name if product.species else 'Unspecified species'} | "
                f"{product.quantity_kg:.2f} kg available"
            )
        )

    def clean(self):
        cleaned_data = super().clean()
        product = cleaned_data.get('product')
        quantity = cleaned_data.get('quantity_kg')
        if product and quantity:
            if quantity <= 0:
                self.add_error('quantity_kg', 'Quantity must be greater than zero.')
            elif quantity > product.quantity_kg:
                self.add_error('quantity_kg', f'Only {product.quantity_kg:.2f} kg is available for this product.')
        return cleaned_data


class CustomerLocationForm(forms.ModelForm):
    class Meta:
        model = Customer
        fields = ['map_latitude', 'map_longitude']
        widgets = {
            'map_latitude': forms.NumberInput(attrs={
                'class': 'w-full rounded-md border border-yellow-200 bg-yellow-50 px-3 py-2 text-sm text-gray-900',
                'readonly': 'readonly',
                'step': '0.000001',
            }),
            'map_longitude': forms.NumberInput(attrs={
                'class': 'w-full rounded-md border border-yellow-200 bg-yellow-50 px-3 py-2 text-sm text-gray-900',
                'readonly': 'readonly',
                'step': '0.000001',
            }),
        }


@login_required
def product_create(request):
    if is_customer(request.user):
        return redirect('sales:customer_portal')
    if is_rider(request.user):
        return redirect('sales:rider_portal')
    next_url = request.POST.get('next') or request.GET.get('next')
    if request.method == 'POST':
        data = request.POST.copy()
        data['category'] = data.get('category') or Product.Category.FISH
        data['accent_color'] = data.get('accent') or 'indigo'
        data['icon'] = data.get('icon') or 'fish'
        data['unit_type'] = data.get('unit_type') or Product.UnitType.PCS
        data['quantity_kg'] = data.get('quantity_kg') or '0'
        data['reorder_level_kg'] = data.get('reorder_level_kg') or '0'
        data['unit_price'] = data.get('unit_price') or '0'
        data['price_per_kg'] = data.get('price_per_kg') or '0'
        data['pieces_per_kg'] = data.get('pieces_per_kg') or '1'
        if 'is_active' not in data:
            data['is_active'] = 'on'
        # Ensure format adherence
        data['quantity_kg'] = f"{float(data['quantity_kg']):.2f}" if data['quantity_kg'] else '0.00'
        data['unit_price'] = f"{float(data['unit_price']):.2f}" if data['unit_price'] else '0.00'
        data['price_per_kg'] = f"{float(data['price_per_kg']):.2f}" if data['price_per_kg'] else '0.00'
        data['pieces_per_kg'] = f"{float(data['pieces_per_kg']):.2f}" if data['pieces_per_kg'] else '1.00'
        form = ProductForm(data, user=request.user)
        if form.is_valid():
            product = form.save()
            price_val = product.price_per_kg if product.price_per_kg else product.unit_price
            InputLog.log(
                user=request.user,
                action=InputLog.Action.ADDED,
                module='Product Management',
                target_entity=f'Product: {product.name}',
                details=f'Admin added new product "{product.name}" (Stock: {product.quantity_kg} {product.unit_display} • Price: ₱{price_val:,.2f} • Category: {product.get_category_display()})'
            )
            messages.success(request, f'Product "{product.name}" created successfully!')

            if request.htmx:
                products = Product.objects.filter(is_active=True).select_related('species', 'pond')

            return redirect(next_url or 'sales:list')
        messages.error(request, 'Product creation failed. Check required fields.')
    else:
        form = ProductForm(user=request.user)

    if request.htmx:
        return render(request, 'sales_management/partials/product_form.html', {'form': form})

    return redirect(next_url or 'sales:list')


@login_required
def product_delete(request, product_id):
    if is_customer(request.user):
        return redirect('sales:customer_portal')
    if is_rider(request.user):
        return redirect('sales:rider_portal')
    if request.method != 'POST':
        return redirect('sales:list')

    product = get_object_or_404(Product, pk=product_id)

    product.soft_delete(user=request.user)
    InputLog.log(
        user=request.user,
        action=InputLog.Action.DELETED,
        module='Product Management',
        target_entity=f'Product: {product.name}',
        details=f'Admin moved product "{product.name}" to Bin.'
    )
    messages.success(request, f'Product "{product.name}" moved to Bin. You can restore it anytime from Bin.')

    next_url = request.POST.get('next') or request.GET.get('next')
    return redirect(next_url or 'sales:list')


@login_required
def product_edit(request, product_id):
    if is_customer(request.user):
        return redirect('sales:customer_portal')
    if is_rider(request.user):
        return redirect('sales:rider_portal')
        
    product = get_object_or_404(Product, pk=product_id)

    next_url = request.POST.get('next') or request.GET.get('next')
    if request.method == 'POST':
        name = request.POST.get('name')
        notes = request.POST.get('notes')
        accent = request.POST.get('accent')
        icon = request.POST.get('icon')
        unit_type = request.POST.get('unit_type')
        unit_price = request.POST.get('unit_price')
        price_per_kg = request.POST.get('price_per_kg')
        pieces_per_kg = request.POST.get('pieces_per_kg')
        quantity_kg = request.POST.get('quantity_kg')
        
        if name:
            from decimal import Decimal
            spec_changes = []
            update_fields = []

            old_name = product.name
            # Compare Name
            if name != product.name:
                spec_changes.append(f'Name: "{product.name}" → "{name}"')
                product.name = name
                update_fields.append('name')

            # Compare Notes
            if notes is not None and notes.strip() != (product.notes or '').strip():
                spec_changes.append('Notes')
                product.notes = notes
                update_fields.append('notes')

            # Compare Accent
            if accent and accent != product.accent_color:
                spec_changes.append(f'Accent: "{product.accent_color}" → "{accent}"')
                product.accent_color = accent
                update_fields.append('accent_color')

            # Compare Icon
            if icon and icon != product.icon:
                spec_changes.append(f'Icon: "{product.icon}" → "{icon}"')
                product.icon = icon
                update_fields.append('icon')

            # Compare Unit Type
            if unit_type and unit_type.strip() != (product.unit_type or '').strip():
                spec_changes.append(f'Unit Type: "{product.unit_type}" → "{unit_type}"')
                product.unit_type = unit_type
                update_fields.append('unit_type')

            # Compare Unit Price
            if unit_price is not None and unit_price != '':
                try:
                    new_unit_price = Decimal(f"{float(unit_price):.2f}")
                    if Decimal(str(product.unit_price or 0)) != new_unit_price:
                        spec_changes.append(f'Unit Price: ₱{product.unit_price} → ₱{new_unit_price}')
                        product.unit_price = new_unit_price
                        update_fields.append('unit_price')
                except (ValueError, TypeError):
                    pass

            # Compare Price per kg / Bulk Price
            if price_per_kg is not None and price_per_kg != '':
                try:
                    new_price_per_kg = Decimal(f"{float(price_per_kg):.2f}")
                    if Decimal(str(product.price_per_kg or 0)) != new_price_per_kg:
                        spec_changes.append(f'Price/kg: ₱{product.price_per_kg} → ₱{new_price_per_kg}')
                        product.price_per_kg = new_price_per_kg
                        update_fields.append('price_per_kg')
                except (ValueError, TypeError):
                    pass

            # Compare Pieces per kg / Items per Unit
            if pieces_per_kg is not None and pieces_per_kg != '':
                try:
                    new_pieces_per_kg = Decimal(f"{float(pieces_per_kg):.2f}")
                    if Decimal(str(product.pieces_per_kg or 0)) != new_pieces_per_kg:
                        spec_changes.append(f'Items/Unit: {product.pieces_per_kg} → {new_pieces_per_kg}')
                        product.pieces_per_kg = new_pieces_per_kg
                        update_fields.append('pieces_per_kg')
                except (ValueError, TypeError):
                    pass

            # Compare Stock Quantity (inventory change, not product spec)
            if quantity_kg is not None and quantity_kg != '':
                try:
                    new_quantity_kg = Decimal(f"{float(quantity_kg):.2f}")
                    if Decimal(str(product.quantity_kg or 0)) != new_quantity_kg:
                        product.quantity_kg = new_quantity_kg
                        update_fields.append('quantity_kg')
                except (ValueError, TypeError):
                    pass

            if spec_changes:
                from django.utils import timezone
                product.updated_at = timezone.now()
                update_fields.append('updated_at')
                product.save(update_fields=update_fields)
                if old_name != product.name:
                    from apps.operations.models import Pond, PondFeedingLog, PondMortalityLog
                    Pond.objects.filter(product_name__iexact=old_name).update(product_name=product.name)
                    Pond.objects.filter(product_name_2__iexact=old_name).update(product_name_2=product.name)
                    PondFeedingLog.objects.filter(product_name__iexact=old_name).update(product_name=product.name)
                    PondMortalityLog.objects.filter(product_name__iexact=old_name).update(product_name=product.name)
                InputLog.log(
                    user=request.user,
                    action=InputLog.Action.UPDATED,
                    module='Product Management',
                    target_entity=f'Product: {product.name}',
                    details=f'Admin updated product "{product.name}": {", ".join(spec_changes)}'
                )
                messages.success(request, f'Product "{product.name}" updated successfully!')
            elif update_fields:
                product.save(update_fields=update_fields)
                messages.success(request, f'Product "{product.name}" stock updated successfully!')
            else:
                messages.info(request, f'No changes made to product "{product.name}".')
        else:
            messages.error(request, 'Product name is required.')
        
    return redirect(next_url or 'sales:list')


@login_required
def delivery_create(request):
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response
    if request.method == 'POST':
        form = DeliveryForm(request.POST, user=request.user)
        if form.is_valid():
            delivery = form.save(commit=False)
            delivery.created_by = request.user
            delivery.save()
            messages.success(request, f'Delivery for "{delivery.order.order_number}" created successfully!')

            if request.htmx:
                deliveries = Delivery.objects.select_related('order', 'created_by')

            return redirect('sales:list')
    else:
        form = DeliveryForm(user=request.user)

    if request.htmx:
        return render(request, 'sales_management/partials/delivery_form.html', {'form': form})

    return redirect('sales:list')


def customer_portal(request):
    if request.user.is_authenticated and (is_owner(request.user) or request.user.is_superuser or request.user.is_staff or getattr(request.user, 'role', '') == 'owner'):
        return redirect('dashboard')

    guest_mode = not (request.user.is_authenticated and is_customer(request.user))
    customer = None
    if not guest_mode:
        customer = get_customer_profile(request.user)

    products = Product.objects.filter(is_active=True).select_related('species')
    orders = SalesOrder.objects.select_related('product').filter(customer=customer, status=SalesOrder.Status.PENDING) if customer else []
    deliveries = Delivery.objects.select_related('order').filter(order__customer=customer) if customer else []
    cart_orders_count = len(orders)
    locked_delivery_method = ''
    if orders:
        first_cart_order = orders.order_by('created_at', 'id').first()
        if first_cart_order:
            locked_delivery_method = 'pickup' if (first_cart_order.delivery_address or '').strip().upper() == 'PICKUP' else 'delivery'

    context = {
        'products': products,
        'orders': orders,
        'deliveries': deliveries,
        'order_form': CustomerOrderForm() if not guest_mode else None,
        'location_form': CustomerLocationForm(instance=customer) if customer else None,
        'customer': customer,
        'active_page': 'market',
        'guest_mode': guest_mode,
        'cart_orders_count': cart_orders_count,
        'locked_delivery_method': locked_delivery_method,
        'payment_settings': PaymentSetting.get_settings(),
    }
    return render(request, 'sales_management/customer_portal.html', context)


def customer_orders_page(request):
    customer, needs_login = _resolve_customer_profile(request)
    if needs_login or not customer:
        messages.error(request, 'Please log in to view your orders.')
        return redirect('customer_login')

    cart_orders_count = SalesOrder.objects.filter(customer=customer, status=SalesOrder.Status.PENDING).count()
    raw_orders = list(SalesOrder.objects.select_related('product', 'product__species').filter(customer=customer).exclude(status=SalesOrder.Status.PENDING).order_by('-created_at', '-id'))

    grouped_orders = []
    current_group = None

    for order in raw_orders:
        order_created = order.created_at
        is_same_group = False

        if current_group:
            prev_order = current_group['orders'][-1]
            time_diff = abs((prev_order.created_at - order_created).total_seconds()) if (prev_order.created_at and order_created) else 9999
            updated_diff = abs((prev_order.updated_at - order.updated_at).total_seconds()) if (prev_order.updated_at and order.updated_at) else 9999

            has_same_session = False
            if order.notes and 'Session #' in order.notes and prev_order.notes and 'Session #' in prev_order.notes:
                try:
                    s1 = order.notes.split('Session #')[1].split(')')[0].strip()
                    s2 = prev_order.notes.split('Session #')[1].split(')')[0].strip()
                    if s1 and s2 and s1 == s2:
                        has_same_session = True
                except Exception:
                    pass

            is_same_order_number = bool(order.order_number and prev_order.order_number and order.order_number == prev_order.order_number)
            # Group if matching order number, same PayMongo session, or checked out/created together with matching status/payment/address
            if is_same_order_number or has_same_session or ((time_diff <= 300 or updated_diff <= 60) and 
                order.status == prev_order.status and 
                order.payment_status == prev_order.payment_status and 
                (order.delivery_address or '').strip().upper() == (prev_order.delivery_address or '').strip().upper()):
                is_same_group = True

        if order.product:
            unit_display = order.product.bulk_unit_display if (order.notes and '[KG]' in order.notes) else 'pcs'
        else:
            unit_display = 'kg' if (order.notes and '[KG]' in order.notes) else 'pcs'
        item_data = {
            'id': order.id,
            'order_number': order.order_number,
            'product_name': order.product.name if order.product else 'Aquaculture Product',
            'species_name': order.product.species.name if (order.product and order.product.species) else '',
            'quantity': float(order.quantity_kg),
            'unit': unit_display,
            'price_per_unit': float(order.price_per_kg),
            'subtotal': float(order.total_amount),
            'order_obj': order,
        }

        if is_same_group and current_group:
            current_group['items'].append(item_data)
            current_group['orders'].append(order)
            current_group['total_amount'] += float(order.total_amount)
            current_group['total_items_count'] += 1
            if order.receipt_image:
                current_group['has_receipt_image'] = True
                current_group['receipt_order_id'] = order.id
        else:
            has_receipt = bool(order.receipt_image)
            current_group = {
                'id': order.id,
                'order_number': order.order_number,
                'created_at': order.created_at,
                'status': order.status,
                'status_display': order.get_status_display(),
                'payment_status': order.payment_status,
                'payment_status_display': order.get_payment_status_display(),
                'payment_method': order.payment_method_display,
                'has_receipt_image': has_receipt,
                'receipt_order_id': order.id if has_receipt else None,
                'delivery_address': order.delivery_address or customer.address or 'Pickup',
                'notes': order.notes or '',
                'total_amount': float(order.total_amount),
                'total_items_count': 1,
                'items': [item_data],
                'orders': [order],
            }
            grouped_orders.append(current_group)

    context = {
        'customer': customer,
        'products': Product.objects.filter(is_active=True).select_related('species'),
        'orders': raw_orders,
        'grouped_orders': grouped_orders,
        'deliveries': Delivery.objects.select_related('order').filter(order__customer=customer),
        'order_form': CustomerOrderForm(),
        'location_form': CustomerLocationForm(instance=customer),
        'active_page': 'orders',
        'guest_mode': False,
        'cart_orders_count': cart_orders_count,
        'payment_settings': PaymentSetting.get_settings(),
    }
    return render(request, 'sales_management/customer_portal.html', context)





def customer_account_page(request):
    customer, needs_login = _resolve_customer_profile(request)
    if needs_login or not customer:
        messages.error(request, 'Please log in to access your account.')
        return redirect('customer_login')

    cart_orders_count = SalesOrder.objects.filter(customer=customer, status=SalesOrder.Status.PENDING).count()
    context = {
        'customer': customer,
        'products': Product.objects.filter(is_active=True).select_related('species'),
        'orders': SalesOrder.objects.select_related('product').filter(customer=customer),
        'deliveries': Delivery.objects.select_related('order').filter(order__customer=customer),
        'order_form': CustomerOrderForm(),
        'location_form': CustomerLocationForm(instance=customer),
        'active_page': 'account',
        'guest_mode': False,
        'cart_orders_count': cart_orders_count,
        'payment_settings': PaymentSetting.get_settings(),
    }
    return render(request, 'sales_management/customer_portal.html', context)


def customer_location_update(request):
    customer, needs_login = _resolve_customer_profile(request)
    if needs_login or not customer:
        from django.http import JsonResponse
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'address' in request.POST:
            return JsonResponse({'success': False, 'error': 'Please log in first.'})
        messages.error(request, 'Please log in first.')
        return redirect('customer_login')

    if request.method == 'POST':
        address = request.POST.get('address')
        if address:
            customer.address = address
            customer.save()
            # Also update pending cart orders delivery address
            from apps.sales.models import SalesOrder
            SalesOrder.objects.filter(customer=customer, status=SalesOrder.Status.PENDING).update(delivery_address=address)
        
        lat = request.POST.get('map_latitude')
        lng = request.POST.get('map_longitude')
        if lat and lng:
            customer.map_latitude = lat
            customer.map_longitude = lng
            customer.save()

        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'address' in request.POST:
            from django.http import JsonResponse
            return JsonResponse({'success': True})

        messages.success(request, 'Location updated successfully.')
    return redirect('sales:customer_account_page')


def customer_cart_page(request):
    customer, needs_login = _resolve_customer_profile(request)
    if needs_login or not customer:
        messages.error(request, 'Please log in to checkout.')
        return redirect('customer_login')

    orders = SalesOrder.objects.select_related('product').filter(customer=customer, status=SalesOrder.Status.PENDING)
    cart_orders_count = len(orders)
    context = {
        'customer': customer,
        'products': Product.objects.filter(is_active=True).select_related('species'),
        'orders': orders,
        'deliveries': Delivery.objects.select_related('order').filter(order__customer=customer),
        'order_form': CustomerOrderForm(),
        'location_form': CustomerLocationForm(instance=customer),
        'active_page': 'cart',
        'guest_mode': False,
        'cart_orders_count': cart_orders_count,
        'payment_settings': PaymentSetting.get_settings(),
    }
    return render(request, 'sales_management/customer_portal.html', context)


def customer_order_create(request):
    customer, needs_login = _resolve_customer_profile(request)
    if needs_login or not customer:
        messages.error(request, 'Please log in to place an order.')
        return redirect('customer_login')

    if request.method == 'POST':
        form = CustomerOrderForm(request.POST)
        if form.is_valid():
            order = form.save(commit=False)
            order.customer = customer
            order.order_number = generate_order_number()
            order.order_date = datetime.date.today()
            pricing_unit = request.POST.get('pricing_unit', 'pc')
            if order.product:
                has_unit_price = bool(order.product.unit_price and order.product.unit_price > 0)
                has_bulk_price = bool(order.product.price_per_kg and order.product.price_per_kg > 0)
                if pricing_unit == 'kg':
                    if has_bulk_price:
                        order.price_per_kg = order.product.price_per_kg
                    elif has_unit_price:
                        order.price_per_kg = order.product.unit_price
                        pricing_unit = 'pc'
                    else:
                        order.price_per_kg = 0
                else:
                    if has_unit_price:
                        order.price_per_kg = order.product.unit_price
                    elif has_bulk_price:
                        order.price_per_kg = order.product.price_per_kg
                        pricing_unit = 'kg'
                    else:
                        order.price_per_kg = 0
            else:
                order.price_per_kg = 0

            order.discount = 0
            order.status = SalesOrder.Status.PENDING
            order.payment_status = SalesOrder.PaymentStatus.UNPAID
            order.order_type = (
                SalesOrder.OrderType.WHOLESALE
                if order.quantity_kg >= WHOLESALE_MIN_QTY_KG
                else SalesOrder.OrderType.RETAIL
            )
            delivery_method = request.POST.get('delivery_method', '').strip().lower()
            submitted_address = request.POST.get('delivery_address', '').strip()
            existing_cart_order = SalesOrder.objects.filter(customer=customer, status=SalesOrder.Status.PENDING).order_by('created_at', 'id').first()
            if existing_cart_order:
                delivery_method = 'pickup' if (existing_cart_order.delivery_address or '').strip().upper() == 'PICKUP' else 'delivery'
            
            if delivery_method == 'pickup' or (submitted_address.upper() == 'PICKUP' and delivery_method != 'delivery'):
                order.delivery_address = 'PICKUP'
            else:
                if submitted_address and submitted_address.upper() != 'PICKUP' and submitted_address != 'Delivery Address Required':
                    order.delivery_address = submitted_address
                elif customer and customer.address and customer.address.upper() != 'PICKUP':
                    order.delivery_address = customer.address
                else:
                    order.delivery_address = 'Customer Address Pending'

            order.created_by = request.user if request.user.is_authenticated else None
            
            unit_prefix = f"[{pricing_unit.upper()}]"
            if not order.notes or unit_prefix not in order.notes:
                order.notes = f"{unit_prefix} {order.notes or ''}".strip()

            requested_pieces = _get_order_requested_pieces(order)
            if order.product and requested_pieces > Decimal(str(order.product.quantity_kg or 0)):
                messages.error(
                    request,
                    f'Not enough stock for "{order.product.name}". Requested {requested_pieces:g} pcs, only {Decimal(str(order.product.quantity_kg or 0)):g} pcs available.'
                )
                return redirect('sales:customer_portal')

            order.total_amount = (order.quantity_kg * order.price_per_kg)
            order.save()

            if request.htmx:
                from django.http import HttpResponse
                response = HttpResponse()
                response['HX-Redirect'] = request.build_absolute_uri('/sales/market/cart/')
                return response

            return redirect('sales:customer_cart_page')
    else:
        form = CustomerOrderForm()

    if request.htmx:
        return render(request, 'sales_management/partials/customer_order_form.html', {'form': form})

    return redirect('sales:customer_portal')


def _get_editable_customer_order(request, order_id):
    """Validate that the requester owns the order and that it is still pending/unpaid."""
    if not request.user.is_authenticated:
        return None, JsonResponse({'success': False, 'error': 'Unauthorized'}, status=401)
    order = get_object_or_404(SalesOrder, id=order_id)
    customer = get_customer_profile(request.user)
    if not customer or order.customer != customer:
        return None, JsonResponse({'success': False, 'error': 'Unauthorized'}, status=403)
    if order.status != SalesOrder.Status.PENDING or order.payment_status == SalesOrder.PaymentStatus.PAID:
        return None, JsonResponse({'success': False, 'error': 'Only pending unpaid orders can be modified.'}, status=400)
    return order, None


def customer_order_toggle_delivery_method(request, order_id):
    order, err = _get_editable_customer_order(request, order_id)
    if err:
        return err
    customer = order.customer

    if request.method == 'POST':
        try:
            data = json.loads(request.body) if request.body else {}
            target_method = data.get('delivery_method')
            
            if target_method:
                is_pickup = (target_method.lower() == 'pickup')
            else:
                is_pickup = not (order.delivery_address and order.delivery_address.upper() == 'PICKUP')
                
            if is_pickup:
                order.delivery_address = 'PICKUP'
            else:
                raw_addr = customer.address if (customer and customer.address and customer.address.upper() != 'PICKUP') else ''
                order.delivery_address = raw_addr or 'Customer Address Pending'
            order.save(update_fields=['delivery_address'])
            return JsonResponse({
                'success': True,
                'delivery_address': order.delivery_address,
                'is_pickup': order.delivery_address.upper() == 'PICKUP'
            })
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)})
            
    return JsonResponse({'success': False, 'error': 'POST request required'}, status=400)


def customer_order_update_quantity(request, order_id):
    order, err = _get_editable_customer_order(request, order_id)
    if err:
        return err

    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            qty = Decimal(str(data.get('quantity', 1)))
            if qty <= 0:
                return JsonResponse({'success': False, 'error': 'Quantity must be positive'})
            
            order.quantity_kg = qty
            requested_pieces = _get_order_requested_pieces(order)
            if order.product and requested_pieces > Decimal(str(order.product.quantity_kg or 0)):
                return JsonResponse({
                    'success': False,
                    'error': f'Only {Decimal(str(order.product.quantity_kg or 0)):g} pcs available for "{order.product.name}".'
                })
            order.total_amount = qty * Decimal(str(order.price_per_kg or 0))
            order.save()
            return JsonResponse({
                'success': True,
                'total_amount': float(order.total_amount),
                'quantity_kg': float(order.quantity_kg)
            })
        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)})
            
    return JsonResponse({'success': False, 'error': 'POST request required'}, status=400)


def customer_order_delete(request, order_id):
    if not request.user.is_authenticated:
        messages.error(request, 'Please log in first.')
        return redirect('customer_login')
        
    customer = get_customer_profile(request.user)
    order = get_object_or_404(SalesOrder, id=order_id)
    if not customer or order.customer != customer:
        messages.error(request, 'Unauthorized action.')
        return redirect('sales:customer_orders_page')
        
    if order.status != SalesOrder.Status.PENDING:
        messages.error(request, 'Cannot remove a finalized order.')
        return redirect('sales:customer_orders_page')
        
    ord_num = order.order_number
    prod_name = order.product.name if order.product else 'Crayfish Item'
    InputLog.log(
        user=request.user,
        action=InputLog.Action.DELETED,
        module='Storefront Cart',
        target_entity=f'Order #{ord_num}',
        details=f'Customer {customer.name} removed {prod_name} ({order.quantity_kg} kg) from cart.'
    )
    order.delete()
    messages.success(request, 'Item removed from your cart.')
    return redirect('sales:customer_orders_page')


def customer_checkout_submit(request):
    customer, needs_login = _resolve_customer_profile(request)
    if needs_login or not customer:
        from django.http import JsonResponse
        return JsonResponse({'success': False, 'error': 'Please log in first.'})

    if request.method == 'POST':
        import json
        import base64
        try:
            data = json.loads(request.body)
            order_ids = data.get('order_ids', [])
            payment_method = data.get('payment_method', 'cod')
            payment_reference = data.get('payment_reference', '').strip()
            receipt_base64 = data.get('receipt_image_base64')
            delivery_address = data.get('delivery_address', '').strip()
            map_lat = data.get('map_latitude')
            map_lng = data.get('map_longitude')
        except Exception:
            order_ids = []
            payment_method = 'cod'
            payment_reference = ''
            receipt_base64 = None
            delivery_address = ''
            map_lat = None
            map_lng = None

        if delivery_address and delivery_address.upper() != 'PICKUP':
            customer.address = delivery_address
        if map_lat and map_lng:
            try:
                customer.map_latitude = Decimal(str(map_lat))
                customer.map_longitude = Decimal(str(map_lng))
            except Exception:
                pass
        customer.save()
            
        receipt_bytes = None
        if receipt_base64 and ',' in receipt_base64:
            try:
                header, encoded = receipt_base64.split(',', 1)
                receipt_bytes = base64.b64decode(encoded)
            except Exception:
                receipt_bytes = None
            
        from apps.sales.models import SalesOrder
        from django.urls import reverse
        if order_ids:
            orders_to_place = list(SalesOrder.objects.filter(customer=customer, id__in=order_ids, status=SalesOrder.Status.PENDING))
        else:
            orders_to_place = list(SalesOrder.objects.filter(customer=customer, status=SalesOrder.Status.PENDING))
            
        if not orders_to_place:
            from django.http import JsonResponse
            return JsonResponse({'success': False, 'error': 'No items found in cart.'})

        # Ensure that if any order is for delivery, customer must provide a location/address
        has_delivery = any((order.delivery_address or '').upper() != 'PICKUP' for order in orders_to_place)
        if has_delivery:
            final_address = delivery_address or customer.address
            if not final_address or len(final_address.strip()) < 5:
                from django.http import JsonResponse
                return JsonResponse({'success': False, 'error': 'Delivery location and address are required. Please input your delivery address to proceed.'})

        # Validate available stock before confirming any order
        for order in orders_to_place:
            requested_pieces = _get_order_requested_pieces(order)
            if order.product and requested_pieces > Decimal(str(order.product.quantity_kg or 0)):
                return JsonResponse({
                    'success': False,
                    'error': f'Not enough stock for "{order.product.name}". Requested {requested_pieces:g} pcs, available: {Decimal(str(order.product.quantity_kg or 0)):g} pcs.'
                })

        # Update delivery address on all placed orders if provided
        for order in orders_to_place:
            if delivery_address and (order.delivery_address or '').upper() != 'PICKUP':
                order.delivery_address = delivery_address

        # Automated GCash Flow via PayMongo
        if payment_method == 'gcash':
            from apps.sales.paymongo_service import create_paymongo_checkout_session
            
            success_url = request.build_absolute_uri(reverse('sales:paymongo_success')) + f"?orders={','.join(str(o.id) for o in orders_to_place)}"
            cancel_url = request.build_absolute_uri(reverse('sales:customer_cart_page'))
            
            session_data = create_paymongo_checkout_session(orders_to_place, customer, success_url, cancel_url)
            
            # If live PayMongo checkout URL returned, redirect user straight to GCash OTP portal!
            if session_data.get('checkout_url'):
                for order in orders_to_place:
                    unit_info = "[KG] " if (order.notes and '[KG]' in order.notes) else ("[PC] " if (order.notes and '[PC]' in order.notes) else "")
                    order.notes = f"{unit_info}Payment: Automated GCash (Session #{session_data['id']})".strip()
                    order.save(update_fields=['notes', 'delivery_address'])
                from django.http import JsonResponse
                return JsonResponse({'success': True, 'redirect_url': session_data['checkout_url'], 'is_gateway': True})

            if session_data.get('error'):
                from django.http import JsonResponse
                return JsonResponse({'success': False, 'error': session_data['error']})
            
            # Confirm GCash payment with verified reference or uploaded receipt
            ref_label = payment_reference if payment_reference else "Verified Online"
            for order in orders_to_place:
                unit_info = "[KG] " if (order.notes and '[KG]' in order.notes) else ("[PC] " if (order.notes and '[PC]' in order.notes) else "")
                order.status = SalesOrder.Status.CONFIRMED
                order.payment_status = SalesOrder.PaymentStatus.PAID if receipt_bytes else SalesOrder.PaymentStatus.UNPAID
                order.notes = f"{unit_info}Payment: GCash ({ref_label})".strip()
                if receipt_bytes:
                    order.receipt_image = receipt_bytes
                order.save()
                _deduct_order_stock_once(order)
            _sync_order_deliveries()
            from django.http import JsonResponse
            return JsonResponse({'success': True, 'redirect_url': reverse('sales:customer_orders_page'), 'is_gateway': False})

        # Cash / Cash on Delivery flow
        for order in orders_to_place:
            unit_info = "[KG] " if (order.notes and '[KG]' in order.notes) else ("[PC] " if (order.notes and '[PC]' in order.notes) else "")
            order.status = SalesOrder.Status.CONFIRMED
            order.payment_status = SalesOrder.PaymentStatus.UNPAID
            
            is_pickup = (order.delivery_address and order.delivery_address.upper() == 'PICKUP')
            method_label = "Cash (Pickup)" if is_pickup else "Cash on Delivery"
                
            order.notes = f"{unit_info}Payment: {method_label}".strip()
            order.save()
            _deduct_order_stock_once(order)
            
        _sync_order_deliveries()
        from django.http import JsonResponse
        return JsonResponse({'success': True, 'redirect_url': reverse('sales:customer_orders_page'), 'is_gateway': False})

    from django.http import JsonResponse
    return JsonResponse({'success': False, 'error': 'POST required'})


def _get_order_requested_pieces(order):
    """Return total piece count for an order, accounting for [KG] bulk unit conversion."""
    is_kg = '[KG]' in (order.notes or '')
    qty = Decimal(str(order.quantity_kg or 0))
    if is_kg and order.product and order.product.pieces_per_kg and order.product.pieces_per_kg > 0:
        return qty * Decimal(str(order.product.pieces_per_kg))
    return qty


def _deduct_order_stock_once(order):
    """Deduct product stock for an order once, handling [KG] pieces_per_kg conversion."""
    if not order.product or order.stock_deducted:
        return
    deduct_qty = _get_order_requested_pieces(order)
    current_stock = Decimal(str(order.product.quantity_kg or 0))
    if deduct_qty > 0 and current_stock >= deduct_qty:
        order.product.quantity_kg = max(current_stock - deduct_qty, Decimal('0'))
        order.product.save(update_fields=['quantity_kg'])
        order.stock_deducted = True
        order.save(update_fields=['stock_deducted'])


def _sync_order_deliveries():
    """Auto-sync delivery records for all approved/confirmed delivery orders."""
    missing_deliveries = SalesOrder.objects.exclude(
        delivery_address__iexact='pickup'
    ).exclude(
        delivery_address=''
    ).filter(
        status__in=[
            SalesOrder.Status.CONFIRMED,
            SalesOrder.Status.PROCESSING,
            SalesOrder.Status.SHIPPED,
            SalesOrder.Status.DELIVERED,
            SalesOrder.Status.COMPLETED,
        ],
        deliveries__isnull=True
    ).select_related('created_by')

    for ord_obj in missing_deliveries:
        if ord_obj.status in [SalesOrder.Status.DELIVERED, SalesOrder.Status.COMPLETED]:
            deliv_status = Delivery.Status.DELIVERED
            deliv_date = ord_obj.order_date
        elif ord_obj.status == SalesOrder.Status.SHIPPED:
            deliv_status = Delivery.Status.IN_TRANSIT
            deliv_date = None
        else:
            deliv_status = Delivery.Status.SCHEDULED
            deliv_date = None

        owner_approver = ord_obj.created_by if (ord_obj.created_by and getattr(ord_obj.created_by, 'role', '') == 'owner') else User.objects.filter(role='owner').first()
        Delivery.objects.create(
            order=ord_obj,
            scheduled_date=ord_obj.order_date,
            delivered_date=deliv_date,
            delivery_location=ord_obj.delivery_address or ord_obj.customer.address or "Customer Address",
            quantity_kg=ord_obj.quantity_kg,
            status=deliv_status,
            created_by=owner_approver
        )


def paymongo_payment_success(request):
    """Callback after successful automated GCash payment."""
    customer, needs_login = _resolve_customer_profile(request)
    order_ids_param = request.GET.get('orders', '')
    if order_ids_param:
        order_ids = [int(x) for x in order_ids_param.split(',') if x.isdigit()]
        from apps.sales.models import SalesOrder
        orders = SalesOrder.objects.filter(id__in=order_ids)
        for order in orders:
            if order.payment_status != SalesOrder.PaymentStatus.PAID:
                order.status = SalesOrder.Status.CONFIRMED
                order.payment_status = SalesOrder.PaymentStatus.PAID
                unit_info = "[KG] " if (order.notes and '[KG]' in order.notes) else ("[PC] " if (order.notes and '[PC]' in order.notes) else "")
                order.notes = f"{unit_info}Payment: Automated GCash (Paid Online)".strip()
                order.save()
            _deduct_order_stock_once(order)
        _sync_order_deliveries()
                
    messages.success(request, '🎉 Payment successful! Your order has been placed.')
    return redirect('sales:customer_orders_page')


@login_required
def delivery_list_page(request):
    """Redirect to unified Track Order page in registry view mode."""
    qs_params = request.GET.copy()
    if 'view' not in qs_params:
        qs_params['view'] = 'registry'
    from django.urls import reverse
    redirect_url = f"{reverse('sales:delivery_track')}?{qs_params.urlencode()}"
    return redirect(redirect_url)


@login_required
def delivery_status_update(request, delivery_id):
    """Assign rider to delivery dispatch."""
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response

    delivery = get_object_or_404(Delivery, pk=delivery_id)
    if request.method == 'POST':
        rider_id = request.POST.get('rider')
        if rider_id:
            try:
                assigned_rider = Rider.objects.get(id=rider_id)
                delivery.rider = assigned_rider
                delivery.save(update_fields=['rider'])
                messages.success(request, f'Rider "{assigned_rider.name}" assigned to order #{delivery.order.order_number}. The rider will accept and update transit in their Driver Portal.')
            except Rider.DoesNotExist:
                pass
        elif 'rider' in request.POST and not rider_id:
            delivery.rider = None
            delivery.save(update_fields=['rider'])
            messages.info(request, f'Rider unassigned from order #{delivery.order.order_number}.')

    next_url = request.POST.get('next') or request.GET.get('next') or 'sales:delivery_list'
    return redirect(next_url)


@login_required
def delivery_edit(request, delivery_id):
    """Edit delivery details."""
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response

    delivery = get_object_or_404(Delivery, pk=delivery_id)
    if request.method == 'POST':
        form = DeliveryForm(request.POST, instance=delivery, user=request.user)
        if form.is_valid():
            deliv = form.save()
            if deliv.status == Delivery.Status.DELIVERED:
                if not deliv.delivered_date:
                    deliv.delivered_date = datetime.date.today()
                    deliv.save(update_fields=['delivered_date'])
                if deliv.order:
                    if deliv.order.status != SalesOrder.Status.COMPLETED:
                        deliv.order.status = SalesOrder.Status.DELIVERED
                    if deliv.order.payment_status == SalesOrder.PaymentStatus.UNPAID:
                        deliv.order.payment_status = SalesOrder.PaymentStatus.PAID
                    deliv.order.save(update_fields=['status', 'payment_status', 'updated_at'])
            messages.success(request, f'Delivery {deliv.order.order_number} updated successfully.')
            return redirect('sales:delivery_list')
    else:
        form = DeliveryForm(instance=delivery, user=request.user)

    return render(request, 'sales_management/partials/delivery_form.html', {'form': form, 'delivery': delivery})


@login_required
def delivery_delete(request, delivery_id):
    """Delete a delivery record."""
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response

    delivery = get_object_or_404(Delivery, pk=delivery_id)
    if request.method == 'POST':
        order_num = delivery.order.order_number
        delivery.delete()
        messages.success(request, f'Delivery for order {order_num} deleted.')
    return redirect('sales:delivery_list')


@login_required
def delivery_logs_page(request):
    """Delivery Audit and Logs page tracking approvals, receipts, proof of delivery, and completion dates."""
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response

    # Base queryset with relations (exclude soft-deleted orders)
    logs_qs = Delivery.objects.select_related(
        'order', 'order__customer', 'order__product', 'order__created_by', 'rider', 'created_by'
    ).filter(order__is_deleted=False)

    # Search query
    query = request.GET.get('q', '').strip()
    if query:
        logs_qs = logs_qs.filter(
            Q(order__order_number__icontains=query) |
            Q(order__customer__name__icontains=query) |
            Q(order__customer__phone__icontains=query) |
            Q(created_by__username__icontains=query) |
            Q(created_by__first_name__icontains=query) |
            Q(created_by__last_name__icontains=query) |
            Q(order__created_by__username__icontains=query) |
            Q(rider__name__icontains=query) |
            Q(delivery_location__icontains=query)
        )

    # Date range filters
    start_date = request.GET.get('start_date', '').strip()
    end_date = request.GET.get('end_date', '').strip()

    if start_date:
        try:
            start_d = datetime.datetime.strptime(start_date, '%Y-%m-%d').date()
            logs_qs = logs_qs.filter(Q(delivered_date__gte=start_d) | (Q(delivered_date__isnull=True) & Q(created_at__date__gte=start_d)))
        except ValueError:
            start_date = ''

    if end_date:
        try:
            end_d = datetime.datetime.strptime(end_date, '%Y-%m-%d').date()
            logs_qs = logs_qs.filter(Q(delivered_date__lte=end_d) | (Q(delivered_date__isnull=True) & Q(created_at__date__lte=end_d)))
        except ValueError:
            end_date = ''

    # Status filter
    status_filter = request.GET.get('status', 'all').strip().lower()
    if status_filter in [Delivery.Status.DELIVERED, Delivery.Status.IN_TRANSIT, Delivery.Status.SCHEDULED, Delivery.Status.CANCELLED]:
        filtered_logs = logs_qs.filter(status=status_filter)
    else:
        status_filter = 'all'
        filtered_logs = logs_qs

    # Ordering: Completed/Delivered orders first, then active/scheduled
    filtered_logs = filtered_logs.order_by(
        Case(
            When(status=Delivery.Status.DELIVERED, then=Value(0)),
            When(status=Delivery.Status.IN_TRANSIT, then=Value(1)),
            When(status=Delivery.Status.SCHEDULED, then=Value(2)),
            default=Value(3),
            output_field=IntegerField(),
        ),
        F('delivered_date').desc(nulls_last=True),
        '-created_at'
    )

    # Group deliveries by checkout batch
    grouped_all_logs = _group_deliveries(list(logs_qs))
    grouped_filtered_logs = _group_deliveries(list(filtered_logs))

    # Aggregates / Stats
    total_logs = len(grouped_all_logs)
    delivered_count = sum(1 for d in grouped_all_logs if d.status == Delivery.Status.DELIVERED)
    in_transit_count = sum(1 for d in grouped_all_logs if d.status == Delivery.Status.IN_TRANSIT)
    scheduled_count = sum(1 for d in grouped_all_logs if d.status == Delivery.Status.SCHEDULED)

    delivered_qs = logs_qs.filter(status=Delivery.Status.DELIVERED)
    total_delivered_kg = delivered_qs.aggregate(total=Sum('quantity_kg'))['total'] or Decimal('0')
    total_delivered_revenue = delivered_qs.aggregate(total=Sum('order__total_amount'))['total'] or Decimal('0')

    # Pagination: 15 per page
    paginator = Paginator(grouped_filtered_logs, 15)
    page_number = request.GET.get('page', 1)
    page_obj = paginator.get_page(page_number)

    # Active Log Type Tab: 'order' vs 'product' vs 'activity' vs 'input'
    tab_filter = request.GET.get('tab', 'order').strip().lower()
    if tab_filter not in ['order', 'product', 'activity', 'input']:
        tab_filter = 'order'

    # Fetch Input / Deletion Logs (Who added that data and deleted that)
    input_logs_qs = InputLog.objects.all()
    if start_date:
        try:
            start_d = datetime.datetime.strptime(start_date, '%Y-%m-%d').date()
            input_logs_qs = input_logs_qs.filter(created_at__date__gte=start_d)
        except ValueError:
            pass
    if end_date:
        try:
            end_d = datetime.datetime.strptime(end_date, '%Y-%m-%d').date()
            input_logs_qs = input_logs_qs.filter(created_at__date__lte=end_d)
        except ValueError:
            pass
    if query:
        input_logs_qs = input_logs_qs.filter(
            Q(user_name__icontains=query) |
            Q(target_entity__icontains=query) |
            Q(module__icontains=query) |
            Q(details__icontains=query) |
            Q(action__icontains=query)
        )
    input_logs_count = input_logs_qs.count()
    input_logs_added_count = input_logs_qs.filter(action=InputLog.Action.ADDED).count()
    input_logs_deleted_count = input_logs_qs.filter(action=InputLog.Action.DELETED).count()

    # Compile structured Activity Logs
    activity_logs = []
    for d in grouped_all_logs:
        approver = d.created_by.get_full_name() if d.created_by else (d.created_by.username if d.created_by else 'Admin')
        prod_summary = getattr(d, 'grouped_items_summary', None) or (f"{d.order.product.name if d.order and d.order.product else 'Stock'} ({d.quantity_kg} pcs)")
        cust_name = d.order.customer.name if d.order and d.order.customer else 'Direct Customer'
        ord_num = getattr(d, 'grouped_order_numbers', None) or (d.order.order_number if d.order else f"DEL-{d.id}")
        
        # 1. Approval / Dispatch Event
        activity_logs.append({
            'timestamp': d.created_at,
            'actor': approver,
            'role': 'Store Manager / Admin',
            'role_badge': 'bg-amber-500/10 text-amber-400 border-amber-500/20',
            'action': 'Dispatch Approved',
            'entity': f"Order #{ord_num}",
            'product': prod_summary,
            'customer': cust_name,
            'details': f"Approved dispatch to {d.delivery_location or 'Customer Address'}",
            'status': 'Approved',
            'status_badge': 'bg-amber-500/15 text-amber-300 border-amber-500/30',
            'icon': '📝'
        })
        
        # 2. Courier Assignment Event
        if d.rider:
            activity_logs.append({
                'timestamp': d.created_at,
                'actor': d.rider.name,
                'role': 'Delivery Rider',
                'role_badge': 'bg-cyan-500/10 text-cyan-400 border-cyan-500/20',
                'action': 'Courier Assigned',
                'entity': f"Order #{ord_num}",
                'product': prod_summary,
                'customer': cust_name,
                'details': f"Assigned to {d.rider.vehicle_type} • Plate: {d.rider.plate_number or 'Unregistered'}",
                'status': 'Assigned',
                'status_badge': 'bg-cyan-500/15 text-cyan-300 border-cyan-500/30',
                'icon': '🛵'
            })
            
        # 3. In-Transit / Completion Event
        if d.status == Delivery.Status.IN_TRANSIT:
            activity_logs.append({
                'timestamp': d.created_at,
                'actor': d.rider.name if d.rider else 'Assigned Courier',
                'role': 'Delivery Rider',
                'role_badge': 'bg-cyan-500/10 text-cyan-400 border-cyan-500/20',
                'action': 'Out for Delivery',
                'entity': f"Order #{ord_num}",
                'product': prod_summary,
                'customer': cust_name,
                'details': f"Live GPS tracking active. En route to {d.delivery_location or cust_name}",
                'status': 'In Transit',
                'status_badge': 'bg-cyan-500/15 text-cyan-300 border-cyan-500/30',
                'icon': '🚚'
            })
        elif d.status == Delivery.Status.DELIVERED:
            from django.utils import timezone
            if d.delivered_date:
                naive_dt = datetime.datetime.combine(d.delivered_date, datetime.time(12, 0))
                deliv_time = timezone.make_aware(naive_dt, timezone.get_current_timezone())
            else:
                deliv_time = d.created_at
            activity_logs.append({
                'timestamp': deliv_time,
                'actor': d.rider.name if d.rider else approver,
                'role': 'Courier / Rider' if d.rider else 'Store Admin',
                'role_badge': 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20',
                'action': 'Drop-off Completed',
                'entity': f"Order #{ord_num}",
                'product': prod_summary,
                'customer': cust_name,
                'details': f"Order successfully fulfilled. Proof of delivery and official receipt generated.",
                'status': 'Delivered',
                'status_badge': 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
                'icon': '✅'
            })

    if query:
        q_lower = query.lower()
        activity_logs = [
            a for a in activity_logs
            if q_lower in a['actor'].lower() or
               q_lower in a['entity'].lower() or
               q_lower in a['product'].lower() or
               q_lower in a['customer'].lower() or
               q_lower in a['action'].lower() or
               q_lower in a['details'].lower()
        ]

    from django.utils import timezone
    activity_logs.sort(key=lambda x: x['timestamp'] if x['timestamp'] else timezone.now(), reverse=True)

    # Product Logs: Snapshot of all active products and their pricing info
    product_logs_qs = Product.objects.filter(is_active=True).select_related('species', 'pond').order_by('name')
    if query:
        product_logs_qs = product_logs_qs.filter(
            Q(name__icontains=query) |
            Q(unit_type__icontains=query) |
            Q(notes__icontains=query) |
            Q(category__icontains=query)
        )
    # Date filter: filter products by their updated_at date
    if start_date:
        try:
            start_d = datetime.datetime.strptime(start_date, '%Y-%m-%d').date()
            product_logs_qs = product_logs_qs.filter(updated_at__date__gte=start_d)
        except ValueError:
            pass
    if end_date:
        try:
            end_d = datetime.datetime.strptime(end_date, '%Y-%m-%d').date()
            product_logs_qs = product_logs_qs.filter(updated_at__date__lte=end_d)
        except ValueError:
            pass
    product_logs_count = product_logs_qs.count()

    # Bin / Archived Records for Audit
    from apps.feed.models import FeedType
    from apps.stock.models import StockBatch

    archived_products_qs = Product.all_objects.filter(is_deleted=True).select_related('species', 'pond', 'deleted_by')
    archived_feed_types_qs = FeedType.all_objects.filter(is_deleted=True).select_related('deleted_by')
    archived_batches_qs = StockBatch.all_objects.filter(is_deleted=True).select_related('species', 'pond', 'deleted_by')
    archived_orders_qs = SalesOrder.all_objects.filter(is_deleted=True).select_related('customer', 'product', 'deleted_by')

    if query:
        archived_products_qs = archived_products_qs.filter(name__icontains=query)
        archived_feed_types_qs = archived_feed_types_qs.filter(name__icontains=query)
        archived_batches_qs = archived_batches_qs.filter(batch_code__icontains=query)
        archived_orders_qs = archived_orders_qs.filter(order_number__icontains=query)

    bin_products = list(archived_products_qs.order_by('-deleted_at'))
    bin_feed_types = list(archived_feed_types_qs.order_by('-deleted_at'))
    bin_batches = list(archived_batches_qs.order_by('-deleted_at'))
    bin_orders = list(archived_orders_qs.order_by('-deleted_at'))

    bin_counts = {
        'products': len(bin_products),
        'feed_types': len(bin_feed_types),
        'batches': len(bin_batches),
        'orders': len(bin_orders),
        'total': len(bin_products) + len(bin_feed_types) + len(bin_batches) + len(bin_orders),
    }

    context = {
        'deliveries': page_obj,
        'page_obj': page_obj,
        'activity_logs': activity_logs,
        'input_logs': input_logs_qs,
        'input_logs_count': input_logs_count,
        'input_logs_added_count': input_logs_added_count,
        'input_logs_deleted_count': input_logs_deleted_count,
        'product_logs': product_logs_qs,
        'product_logs_count': product_logs_count,
        'bin_products': bin_products,
        'bin_feed_types': bin_feed_types,
        'bin_batches': bin_batches,
        'bin_orders': bin_orders,
        'bin_counts': bin_counts,
        'bin_subtab': request.GET.get('bin_tab', 'products'),
        'total_logs': total_logs,
        'delivered_count': delivered_count,
        'in_transit_count': in_transit_count,
        'scheduled_count': scheduled_count,
        'total_delivered_kg': total_delivered_kg,
        'total_delivered_revenue': total_delivered_revenue,
        'status_filter': status_filter,
        'tab_filter': tab_filter,
        'query': query,
        'start_date': start_date,
        'end_date': end_date,
    }
    return render(request, 'sales_management/delivery_logs.html', context)


def _extract_session_tag(notes):
    if notes and 'Session #' in notes:
        try:
            return notes.split('Session #')[1].split(')')[0].strip()
        except Exception:
            return ''
    return ''


def _are_deliveries_same_batch(d1, d2):
    o1 = getattr(d1, 'order', None)
    o2 = getattr(d2, 'order', None)
    if not o1 or not o2 or o1.customer_id != o2.customer_id:
        return False
    if d1.status != d2.status or d1.rider_id != d2.rider_id:
        return False
    if o1.order_number and o2.order_number and o1.order_number == o2.order_number:
        return True
    s1 = _extract_session_tag(o1.notes)
    s2 = _extract_session_tag(o2.notes)
    if s1 and s2 and s1 == s2:
        return True
    loc1 = (d1.delivery_location or o1.delivery_address or '').strip().upper()
    loc2 = (d2.delivery_location or o2.delivery_address or '').strip().upper()
    if loc1 != loc2 or d1.scheduled_date != d2.scheduled_date:
        return False
    created_diff = abs((o1.created_at - o2.created_at).total_seconds()) if (o1.created_at and o2.created_at) else 9999
    updated_diff = abs((o1.updated_at - o2.updated_at).total_seconds()) if (o1.updated_at and o2.updated_at) else 9999
    return created_diff <= 300 or updated_diff <= 60


def _delivery_unit_label(order):
    if not order:
        return 'pcs'
    if order.notes and '[KG]' in order.notes:
        return order.product.bulk_unit_display if order.product else 'kg'
    return 'pcs'


def _group_deliveries(deliveries):
    groups = []
    for d in deliveries:
        matched_group = None
        for g in groups:
            if _are_deliveries_same_batch(g[0], d):
                matched_group = g
                break
        if matched_group is not None:
            matched_group.append(d)
        else:
            groups.append([d])

    grouped = []
    for batch in groups:
        primary = batch[0]
        items = []
        total_amount = Decimal('0')
        order_numbers = []
        for item_d in batch:
            ord_obj = item_d.order
            prod_name = ord_obj.product.name if (ord_obj and ord_obj.product) else 'Aquaculture Order'
            qty = item_d.quantity_kg or (ord_obj.quantity_kg if ord_obj else Decimal('0'))
            unit = _delivery_unit_label(ord_obj)
            items.append({
                'delivery_id': item_d.id,
                'order_number': ord_obj.order_number if ord_obj else f'DEL-{item_d.id}',
                'product_name': prod_name,
                'quantity': qty,
                'unit': unit,
            })
            if ord_obj and ord_obj.total_amount:
                total_amount += Decimal(str(ord_obj.total_amount))
            if ord_obj and ord_obj.order_number and ord_obj.order_number not in order_numbers:
                order_numbers.append(ord_obj.order_number)
        primary.grouped_deliveries = batch
        primary.grouped_items = items
        primary.grouped_items_summary = ', '.join(
            f"{it['product_name']} ({Decimal(str(it['quantity'])):g} {it['unit']})" for it in items
        )
        primary.grouped_total_amount = total_amount
        primary.grouped_order_numbers = ', '.join(order_numbers) if order_numbers else f'DEL-{primary.id}'
        grouped.append(primary)
    return grouped


@login_required
def delivery_track_page(request):
    """Live GPS Delivery Tracking page for staff and owners."""
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response

    all_deliveries_qs = Delivery.objects.select_related(
        'order', 'order__customer', 'order__product', 'order__created_by', 'rider', 'created_by'
    ).all()

    all_deliveries = all_deliveries_qs.order_by(
        Case(
            When(status=Delivery.Status.IN_TRANSIT, then=Value(0)),
            When(status=Delivery.Status.SCHEDULED, then=Value(1)),
            When(status=Delivery.Status.DELIVERED, then=Value(2)),
            default=Value(3),
            output_field=IntegerField(),
        ),
        '-scheduled_date', '-created_at'
    )

    in_transit_count = all_deliveries_qs.filter(status=Delivery.Status.IN_TRANSIT).count()
    scheduled_count = all_deliveries_qs.filter(status=Delivery.Status.SCHEDULED).count()
    delivered_count = all_deliveries_qs.filter(status=Delivery.Status.DELIVERED).count()

    selected_delivery = None
    query = request.GET.get('q', '').strip()
    delivery_id = request.GET.get('id', '').strip()

    if delivery_id and delivery_id.isdigit():
        selected_delivery = all_deliveries_qs.filter(id=int(delivery_id)).first()
    elif query:
        selected_delivery = all_deliveries_qs.filter(
            Q(order__order_number__iexact=query) |
            Q(order__order_number__icontains=query) |
            Q(order__customer__name__icontains=query) |
            Q(order__customer__phone__icontains=query)
        ).first()

    if not selected_delivery:
        selected_delivery = all_deliveries.first()

    import json
    deliveries_data = []
    for d in all_deliveries:
        cust = d.order.customer if d.order else None
        cust_addr = d.delivery_location or (cust.address if cust else '')
        cust_lat = getattr(cust, 'map_latitude', None)
        cust_lng = getattr(cust, 'map_longitude', None)
        
def _resolve_coords(addr_text, c_lat, c_lng):
    """Accurate Geocoding helper for Silay City and Negros Occidental."""
    try:
        if c_lat is not None and c_lng is not None:
            fl_lat, fl_lng = float(c_lat), float(c_lng)
            if 10.0 <= fl_lat <= 11.5 and 122.5 <= fl_lng <= 123.5:
                return fl_lat, fl_lng
    except (ValueError, TypeError):
        pass
    
    a = (addr_text or '').lower()
    if 'mapalaron' in a or ('talisay' in a and ('12' in a or 'zone 12' in a)):
        return 10.7390, 122.9675
    elif 'carmela' in a or 'concepcion' in a:
        return 10.7320, 122.9710
    elif 'matab-ang' in a:
        return 10.7250, 122.9620
    elif 'dos hermanas' in a:
        return 10.7450, 123.0100
    elif 'talisay' in a:
        return 10.7360, 122.9690
    elif 'eustaquio lopez' in a or 'e. lopez' in a or 'e.lopez' in a or 'san jose' in a:
        return 10.8140, 123.0180
    elif 'balaring' in a:
        return 10.8250, 122.9600
    elif 'guinhalaran' in a:
        return 10.7850, 122.9680
    elif 'bagtic' in a:
        return 10.7930, 122.9830
    elif 'malihong' in a or 'lantad' in a:
        return 10.8015, 122.9725
    elif 'mambulac' in a:
        return 10.7995, 122.9710
    elif 'chmsu' in a or 'carlos hilado' in a:
        return 10.7978, 122.9775
    elif 'guimbala-on' in a or 'guimbalaon' in a or 'guimbala' in a:
        return 10.7780, 123.0450
    elif 'kapitan ramon' in a or 'ramon' in a:
        return 10.7910, 123.0020
    elif 'patag' in a:
        return 10.7020, 123.1850
    elif 'rizal' in a:
        return 10.7820, 122.9850
    elif 'barangay i ' in a or 'brgy 1' in a or 'zone 1' in a:
        return 10.7985, 122.9740
    elif 'barangay ii' in a or 'brgy 2' in a or 'zone 2' in a:
        return 10.7965, 122.9760
    elif 'barangay iii' in a or 'brgy 3' in a or 'zone 3' in a:
        return 10.7950, 122.9775
    elif 'barangay iv' in a or 'brgy 4' in a or 'zone 4' in a:
        return 10.7990, 122.9790
    elif 'barangay v' in a or 'brgy 5' in a or 'zone 5' in a:
        return 10.7970, 122.9755
    elif 'barangay vi' in a or 'brgy 6' in a or 'zone 6' in a:
        return 10.7940, 122.9735
    elif 'lacson' in a or 'mandalagan' in a or 'bata' in a:
        return 10.6950, 122.9550
    elif 'bacolod' in a:
        return 10.6765, 122.9510
    elif 'eb magalona' in a or 'e.b. magalona' in a or 'magalona' in a:
        return 10.8490, 122.9900
    elif 'victorias' in a:
        return 10.8980, 123.0800
    return 10.7970, 122.9755


@login_required
def delivery_track_page(request):
    """Live GPS order tracking command center for Logistics & Fleet dispatch with integrated Delivery Dispatch Registry."""
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response

    # Auto-sync delivery records for orders with delivery address
    _sync_order_deliveries()

    base_deliveries_qs = Delivery.objects.select_related(
        'order', 'order__customer', 'order__product', 'rider', 'created_by'
    ).order_by('-scheduled_date', '-created_at')

    base_deliveries_list = list(base_deliveries_qs)
    grouped_all_base = _group_deliveries(base_deliveries_list)

    # Status counts for registry tabs and live tracking (grouped by checkout batch)
    total_deliveries = len(grouped_all_base)
    in_transit_count = sum(1 for d in grouped_all_base if d.status == Delivery.Status.IN_TRANSIT)
    scheduled_count = sum(1 for d in grouped_all_base if d.status == Delivery.Status.SCHEDULED)
    delivered_count = sum(1 for d in grouped_all_base if d.status == Delivery.Status.DELIVERED)
    active_count = scheduled_count + in_transit_count

    # Table status filter: Default to active deliveries (scheduled + in transit)
    status_filter = request.GET.get('status', '').strip().lower()
    if status_filter == 'all':
        table_deliveries_qs = base_deliveries_qs
    elif status_filter in [Delivery.Status.SCHEDULED, Delivery.Status.IN_TRANSIT, Delivery.Status.DELIVERED, Delivery.Status.CANCELLED]:
        table_deliveries_qs = base_deliveries_qs.filter(status=status_filter)
    else:
        table_deliveries_qs = base_deliveries_qs.filter(status__in=[Delivery.Status.SCHEDULED, Delivery.Status.IN_TRANSIT])

    query = request.GET.get('q', '').strip()
    if query:
        table_deliveries_qs = table_deliveries_qs.filter(
            Q(order__order_number__icontains=query) |
            Q(order__customer__name__icontains=query) |
            Q(order__customer__phone__icontains=query) |
            Q(delivery_location__icontains=query) |
            Q(rider__name__icontains=query) |
            Q(notes__icontains=query)
        )
    table_deliveries = _group_deliveries(list(table_deliveries_qs))

    all_deliveries_qs = base_deliveries_qs
    if query and request.GET.get('view') != 'registry':
        all_deliveries_qs = all_deliveries_qs.filter(
            Q(order__order_number__icontains=query) |
            Q(order__customer__name__icontains=query) |
            Q(delivery_location__icontains=query) |
            Q(rider__name__icontains=query)
        )
    all_deliveries = _group_deliveries(list(all_deliveries_qs))

    # Initial selection: prioritizes in_transit, then scheduled, then first item
    selected_delivery = None
    target_id = request.GET.get('id')
    if target_id:
        for d in all_deliveries:
            if any(str(sub.id) == str(target_id) for sub in getattr(d, 'grouped_deliveries', [d])):
                selected_delivery = d
                break

    if not selected_delivery:
        selected_delivery = (
            next((d for d in all_deliveries if d.status == Delivery.Status.IN_TRANSIT), None)
            or next((d for d in all_deliveries if d.status == Delivery.Status.SCHEDULED), None)
            or (all_deliveries[0] if all_deliveries else None)
        )

    # Pre-calculate coordinates & metadata payload for dynamic map switches
    import json
    deliveries_data = []
    for d in all_deliveries:
        cust = d.order.customer if d.order else None
        cust_addr = d.delivery_location or (cust.address if cust else '')
        cust_lat = getattr(cust, 'map_latitude', None)
        cust_lng = getattr(cust, 'map_longitude', None)
        lat, lng = _resolve_coords(cust_addr, cust_lat, cust_lng)

        approver = d.created_by.get_full_name() or d.created_by.username if d.created_by else 'Admin'
        rider_name = d.rider.name if d.rider else 'No rider assigned yet'
        rider_phone = d.rider.phone if (d.rider and d.rider.phone) else ''
        rider_vehicle = f"{d.rider.vehicle_type} • {d.rider.plate_number or 'No plate'}" if d.rider else ''
        prod_name = d.order.product.name if (d.order and d.order.product) else 'Stock Item'

        # Only attach live rider coordinates if the delivery is actively IN_TRANSIT
        if d.status == Delivery.Status.IN_TRANSIT:
            rider_lat = d.current_latitude or (d.rider.current_latitude if d.rider else None)
            rider_lng = d.current_longitude or (d.rider.current_longitude if d.rider else None)
            last_loc = d.rider.last_location_update.strftime('%I:%M:%S %p') if (d.rider and d.rider.last_location_update) else ''
        else:
            rider_lat = None
            rider_lng = None
            last_loc = ''

        deliveries_data.append({
            'id': d.id,
            'order_number': getattr(d, 'grouped_order_numbers', None) or (d.order.order_number if d.order else f'DEL-{d.id}'),
            'status': d.status,
            'status_display': d.get_status_display(),
            'payment_status': d.order.payment_status if d.order else 'unpaid',
            'customer_name': cust.name if cust else 'Customer',
            'customer_phone': cust.phone if cust else '',
            'delivery_location': d.delivery_location or (cust.address if cust else 'Silay City, Negros Occidental'),
            'product_name': getattr(d, 'grouped_items_summary', prod_name),
            'quantity_kg': str(d.quantity_kg),
            'total_amount': float(getattr(d, 'grouped_total_amount', d.order.total_amount if d.order else 0.0)),
            'order_date': d.order.order_date.strftime('%b %d') if (d.order and d.order.order_date) else '',
            'created_by': approver,
            'created_at': d.created_at.strftime('%b %d, %Y • %I:%M %p') if d.created_at else '',
            'delivered_date': d.delivered_date.strftime('%b %d, %Y') if d.delivered_date else '',
            'rider_name': rider_name,
            'rider_phone': rider_phone,
            'rider_vehicle': rider_vehicle,
            'rider_lat': float(rider_lat) if rider_lat is not None else None,
            'rider_lng': float(rider_lng) if rider_lng is not None else None,
            'last_location_update': last_loc,
            'notes': d.notes or '',
            'lat': lat,
            'lng': lng,
        })

    view_mode = request.GET.get('view', '').strip().lower()

    context = {
        'selected_delivery': selected_delivery,
        'all_deliveries': all_deliveries,
        'deliveries': table_deliveries,
        'deliveries_json': json.dumps(deliveries_data),
        'in_transit_count': in_transit_count,
        'scheduled_count': scheduled_count,
        'delivered_count': delivered_count,
        'active_count': active_count,
        'total_deliveries': total_deliveries,
        'status_filter': status_filter or 'active',
        'query': query,
        'view_mode': view_mode,
    }
    return render(request, 'sales_management/track_order.html', context)


@csrf_exempt
def rider_location_update(request):
    """API beacon endpoint for rider mobile device to stream live GPS coordinates."""
    if not request.user.is_authenticated:
        return JsonResponse({'success': False, 'error': 'Authentication required'}, status=401)

    rider = get_rider_profile(request.user)
    is_admin = request.user.is_superuser or is_owner(request.user) or request.user.is_staff
    if not rider and not is_admin:
        return JsonResponse({'success': False, 'error': 'Rider or admin access required'}, status=403)

    lat = request.GET.get('latitude') or request.GET.get('lat')
    lng = request.GET.get('longitude') or request.GET.get('lng')
    delivery_id = request.GET.get('delivery_id')

    # Attempt to parse body as JSON first regardless of Content-Type string variants
    if (lat is None or lng is None) and request.body:
        try:
            data = json.loads(request.body.decode('utf-8'))
            lat = data.get('latitude') or data.get('lat')
            lng = data.get('longitude') or data.get('lng')
            delivery_id = delivery_id or data.get('delivery_id')
        except Exception:
            pass

    # Fallback to form/query parameters
    if lat is None or lng is None:
        lat = request.POST.get('latitude') or request.POST.get('lat')
        lng = request.POST.get('longitude') or request.POST.get('lng')
        delivery_id = delivery_id or request.POST.get('delivery_id')

    try:
        lat = float(lat)
        lng = float(lng)
    except (TypeError, ValueError):
        return JsonResponse({'success': False, 'error': 'Invalid coordinates'}, status=400)

    now = timezone.now()

    if delivery_id:
        delivery = None
        try:
            if str(delivery_id).isdigit():
                delivery = Delivery.objects.filter(pk=int(delivery_id)).first()
            if not delivery:
                delivery = Delivery.objects.filter(order__order_number=str(delivery_id)).first()
        except Exception:
            delivery = None

        if delivery:
            if not is_admin and delivery.rider_id != rider.id:
                return JsonResponse({'success': False, 'error': 'Forbidden'}, status=403)
            delivery.current_latitude = lat
            delivery.current_longitude = lng
            delivery.save(update_fields=['current_latitude', 'current_longitude'])
            if delivery.rider:
                delivery.rider.current_latitude = lat
                delivery.rider.current_longitude = lng
                delivery.rider.last_location_update = now
                delivery.rider.save(update_fields=['current_latitude', 'current_longitude', 'last_location_update'])

    if rider:
        rider.current_latitude = lat
        rider.current_longitude = lng
        rider.last_location_update = now
        rider.save(update_fields=['current_latitude', 'current_longitude', 'last_location_update'])
        Delivery.objects.filter(rider=rider, status=Delivery.Status.IN_TRANSIT).update(
            current_latitude=lat,
            current_longitude=lng
        )

    return JsonResponse({
        'success': True,
        'latitude': lat,
        'longitude': lng,
        'timestamp': now.isoformat()
    })


def delivery_live_status(request, delivery_id):
    """Real-time JSON endpoint for live GPS tracking map polling."""
    delivery = get_object_or_404(Delivery, pk=delivery_id)
    cust = delivery.order.customer if delivery.order else None
    
    # Destination coordinates
    cust_lat = float(cust.map_latitude) if (cust and cust.map_latitude) else None
    cust_lng = float(cust.map_longitude) if (cust and cust.map_longitude) else None
    cust_addr = delivery.delivery_location or (cust.address if cust else '')
    dest_lat, dest_lng = _resolve_coords(cust_addr, cust_lat, cust_lng)

    # Live Rider Coordinates only if actively in transit
    if delivery.status == Delivery.Status.IN_TRANSIT:
        rider_lat = delivery.current_latitude or (delivery.rider.current_latitude if delivery.rider else None)
        rider_lng = delivery.current_longitude or (delivery.rider.current_longitude if delivery.rider else None)
        last_update = delivery.rider.last_location_update.strftime('%I:%M:%S %p') if (delivery.rider and delivery.rider.last_location_update) else ''
    else:
        rider_lat = None
        rider_lng = None
        last_update = ''

    return JsonResponse({
        'success': True,
        'id': delivery.id,
        'status': delivery.status,
        'status_display': delivery.get_status_display(),
        'rider_name': delivery.rider.name if delivery.rider else 'Assigned Courier',
        'rider_phone': delivery.rider.phone if (delivery.rider and delivery.rider.phone) else '',
        'rider_lat': float(rider_lat) if rider_lat is not None else None,
        'rider_lng': float(rider_lng) if rider_lng is not None else None,
        'dest_lat': float(dest_lat) if dest_lat is not None else None,
        'dest_lng': float(dest_lng) if dest_lng is not None else None,
        'last_location_update': last_update,
        'total_amount': float(delivery.order.total_amount) if (delivery.order and delivery.order.total_amount) else 0.0,
        'payment_status': delivery.order.payment_status if delivery.order else 'unpaid',
    })


# ============================================================
# RIDERS MANAGEMENT VIEWS
# ============================================================

@login_required
def rider_list_page(request):
    """Riders management sub-page."""
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response

    riders_qs = Rider.objects.filter(is_active=True).prefetch_related('deliveries')

    status_filter = request.GET.get('status', '').strip().lower()
    if status_filter and status_filter in [Rider.Status.AVAILABLE, Rider.Status.ON_DELIVERY, Rider.Status.OFF_DUTY]:
        riders = riders_qs.filter(status=status_filter)
    else:
        riders = riders_qs

    query = request.GET.get('q', '').strip()
    if query:
        riders = riders.filter(
            Q(name__icontains=query) |
            Q(phone__icontains=query) |
            Q(vehicle_type__icontains=query) |
            Q(plate_number__icontains=query) |
            Q(notes__icontains=query)
        )

    total_riders = riders_qs.count()
    available_count = riders_qs.filter(status=Rider.Status.AVAILABLE).count()
    on_delivery_count = riders_qs.filter(status=Rider.Status.ON_DELIVERY).count()
    off_duty_count = riders_qs.filter(status=Rider.Status.OFF_DUTY).count()

    form = RiderForm()

    context = {
        'riders': riders,
        'form': form,
        'total_riders': total_riders,
        'available_count': available_count,
        'on_delivery_count': on_delivery_count,
        'off_duty_count': off_duty_count,
        'status_filter': status_filter,
        'query': query,
    }
    return render(request, 'sales_management/rider_list.html', context)


@login_required
def rider_create(request):
    """Create a new rider and linked user account."""
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response

    if request.method == 'POST':
        form = RiderForm(request.POST, request.FILES)
        password = request.POST.get('password', '').strip()

        if not password:
            messages.error(request, 'Password is required to create a rider login account.')
            return redirect('sales:rider_list')

        if form.is_valid():
            rider = form.save(commit=False)
            phone = rider.phone.strip()
            name = rider.name.strip()

            # Create or link User account using phone as username
            user = User.objects.filter(username__iexact=phone).first()
            if user and Rider.objects.filter(user=user).exists():
                messages.error(request, f'A rider account with phone "{phone}" already exists.')
                return redirect('sales:rider_list')
            if not user:
                user = User(
                    username=phone,
                    first_name=name,
                    phone=phone,
                    role=User.Role.RIDER,
                    is_active=True,
                )
                user.set_password(password)
                user.save()
            else:
                user.first_name = name
                user.phone = phone
                user.role = User.Role.RIDER
                user.is_active = True
                user.set_password(password)
                user.save()

            rider.user = user
            rider.save()
            InputLog.log(
                user=request.user,
                action=InputLog.Action.ADDED,
                module='Logistics & Dispatch',
                target_entity=f'Rider: {rider.name}',
                details=f'Admin registered delivery driver "{rider.name}" (Phone: {phone} • Vehicle: {rider.vehicle_type} • Plate: {rider.plate_number or "Unregistered"})'
            )
            messages.success(request, f'Rider "{rider.name}" and account ({phone}) created successfully!')
        else:
            err_parts = [f"{field}: {', '.join(errs)}" for field, errs in form.errors.items()]
            messages.error(request, f'Failed to add rider: {"; ".join(err_parts)}')
    return redirect('sales:rider_list')


@login_required
def rider_edit(request, rider_id):
    """Edit rider information."""
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response

    rider = get_object_or_404(Rider, pk=rider_id)
    if request.method == 'POST':
        form = RiderForm(request.POST, request.FILES, instance=rider)
        if form.is_valid():
            form.save()
            messages.success(request, f'Rider "{rider.name}" updated successfully.')
        else:
            messages.error(request, 'Failed to update rider.')
    return redirect('sales:rider_list')


@login_required
def rider_status_update(request, rider_id):
    """Quick update rider status."""
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response

    rider = get_object_or_404(Rider, pk=rider_id)
    if request.method == 'POST':
        new_status = request.POST.get('status')
        if new_status in [s.value for s in Rider.Status]:
            rider.status = new_status
            rider.save(update_fields=['status', 'updated_at'])
            messages.success(request, f'Rider "{rider.name}" is now {rider.get_status_display()}.')
        else:
            messages.error(request, 'Invalid rider status.')
    return redirect('sales:rider_list')


@login_required
def rider_delete(request, rider_id):
    """Delete a rider and clean up linked user."""
    access_response = _ensure_sales_owner(request)
    if access_response:
        return access_response

    rider = get_object_or_404(Rider, pk=rider_id)
    if request.method == 'POST':
        name = rider.name
        user = rider.user
        # Unlink any deliveries assigned to this rider first
        rider.deliveries.update(rider=None)
        rider.delete()
        if user and user.role == User.Role.RIDER:
            user.delete()
        InputLog.log(
            user=request.user,
            action=InputLog.Action.DELETED,
            module='Logistics & Dispatch',
            target_entity=f'Rider: {name}',
            details=f'Admin deleted delivery rider profile "{name}"'
        )
        messages.success(request, f'Rider "{name}" removed from registry.')
    return redirect('sales:rider_list')


# ============================================================
# RIDER DRIVER APP / PORTAL VIEWS (Grab-inspired Experience)
# ============================================================

@login_required
def rider_portal(request):
    """
    Grab-inspired Driver App for Couriers:
    Shows assigned dispatches, pickup/dropoff routing, customer contact,
    interactive location pin map, and one-tap status updates.
    """
    if is_customer(request.user):
        return redirect('sales:customer_portal')

    rider = get_rider_profile(request.user)
    if not rider:
        if is_rider(request.user):
            rider = Rider.objects.create(
                user=request.user,
                name=request.user.get_full_name() or request.user.username,
                phone=request.user.phone or request.user.username,
                vehicle_type="Motorcycle",
                status=Rider.Status.AVAILABLE,
            )
        else:
            messages.error(request, 'You do not have rider driver permissions.')
            return redirect('dashboard')

    # Ensure all new customer delivery orders have a Delivery dispatch record
    _sync_order_deliveries()

    deliveries_qs = Delivery.objects.filter(rider=rider).select_related('order', 'order__customer', 'order__product').order_by('-scheduled_date', '-id')

    active_deliveries_qs = deliveries_qs.filter(status__in=[Delivery.Status.SCHEDULED, Delivery.Status.IN_TRANSIT])

    active_deliveries = _group_deliveries(list(active_deliveries_qs))
    active_count = len(active_deliveries)
    in_transit_count = sum(1 for d in active_deliveries if d.status == Delivery.Status.IN_TRANSIT)
    for d in active_deliveries:
        cust = d.order.customer if d.order else None
        cust_addr = d.delivery_location or (cust.address if cust else '')
        cust_lat = getattr(cust, 'map_latitude', None)
        cust_lng = getattr(cust, 'map_longitude', None)
        res_lat, res_lng = _resolve_coords(cust_addr, cust_lat, cust_lng)
        d.resolved_dest_lat = res_lat
        d.resolved_dest_lng = res_lng

    completed_deliveries = _group_deliveries(list(deliveries_qs.filter(status=Delivery.Status.DELIVERED)))

    # Available / Unassigned delivery dispatches that riders can claim
    available_deliveries_qs = Delivery.objects.filter(
        rider__isnull=True,
        status=Delivery.Status.SCHEDULED
    ).exclude(
        delivery_location__iexact='pickup'
    ).select_related('order', 'order__customer', 'order__product').order_by('-scheduled_date', '-id')
    available_deliveries = _group_deliveries(list(available_deliveries_qs))

    available_count = len(available_deliveries)
    completed_count = len(completed_deliveries)
    total_volume_today = deliveries_qs.filter(delivered_date=datetime.date.today()).aggregate(total=Sum('quantity_kg'))['total'] or 0

    context = {
        'rider': rider,
        'available_deliveries': available_deliveries,
        'available_count': available_count,
        'active_deliveries': active_deliveries,
        'completed_deliveries': completed_deliveries,
        'active_count': active_count,
        'in_transit_count': in_transit_count,
        'completed_count': completed_count,
        'total_volume_today': total_volume_today,
    }
    return render(request, 'sales_management/rider_portal.html', context)


@login_required
def rider_delivery_action(request, delivery_id):
    """Update delivery progress by rider (Claim / Start transit / Mark delivered)."""
    rider = get_rider_profile(request.user)
    if not rider:
        messages.error(request, 'Rider access required.')
        return redirect('sales:rider_portal')

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'claim_order':
            delivery = get_object_or_404(Delivery, pk=delivery_id, rider__isnull=True)
            siblings = [
                cand for cand in Delivery.objects.filter(
                    rider__isnull=True,
                    status=delivery.status,
                ).select_related('order', 'order__customer', 'order__product')
                if cand.id == delivery.id or _are_deliveries_same_batch(delivery, cand)
            ]
            for d_item in siblings:
                d_item.rider = rider
                d_item.save(update_fields=['rider'])
            order_label = ', '.join(
                d_item.order.order_number for d_item in siblings if d_item.order and d_item.order.order_number
            ) or (delivery.order.order_number if delivery.order else f'DEL-{delivery.id}')
            messages.success(request, f'Order #{order_label} accepted! It is now in your active deliveries.')
            return redirect('sales:rider_portal')

        delivery = get_object_or_404(Delivery, pk=delivery_id, rider=rider)
        siblings = [
            cand for cand in Delivery.objects.filter(
                rider=rider,
                status=delivery.status,
            ).select_related('order', 'order__customer', 'order__product')
            if cand.id == delivery.id or _are_deliveries_same_batch(delivery, cand)
        ]
        if action == 'start_transit':
            for d_item in siblings:
                d_item.status = Delivery.Status.IN_TRANSIT
                d_item.save(update_fields=['status'])
            rider.status = Rider.Status.ON_DELIVERY
            rider.save(update_fields=['status', 'updated_at'])
            messages.success(request, f'Delivery #{delivery.order.order_number} is now IN TRANSIT! Drive safely.')
        elif action == 'mark_delivered':
            photo = request.FILES.get('proof_of_delivery')
            photo_bytes = photo.read() if photo else None
            for idx, d_item in enumerate(siblings):
                d_item.status = Delivery.Status.DELIVERED
                d_item.delivered_date = datetime.date.today()
                if photo:
                    if idx > 0:
                        from django.core.files.base import ContentFile
                        d_item.proof_of_delivery.save(photo.name, ContentFile(photo_bytes), save=False)
                    else:
                        photo.seek(0)
                        d_item.proof_of_delivery = photo
                    if d_item.order and not d_item.order.receipt_image and photo_bytes:
                        try:
                            d_item.order.receipt_image = photo_bytes
                            d_item.order.save(update_fields=['receipt_image'])
                        except Exception:
                            pass
                update_fields = ['status', 'delivered_date', 'proof_of_delivery'] if photo else ['status', 'delivered_date']
                d_item.save(update_fields=update_fields)

                # Sync order status & payment
                if d_item.order:
                    if d_item.order.status != SalesOrder.Status.COMPLETED:
                        d_item.order.status = SalesOrder.Status.DELIVERED
                    if d_item.order.payment_status == SalesOrder.PaymentStatus.UNPAID:
                        d_item.order.payment_status = SalesOrder.PaymentStatus.PAID
                    d_item.order.save(update_fields=['status', 'payment_status', 'updated_at'])

            if not rider.deliveries.filter(status=Delivery.Status.IN_TRANSIT).exists():
                rider.status = Rider.Status.AVAILABLE
                rider.save(update_fields=['status', 'updated_at'])

            # Log audit record for Admin updates
            try:
                from .models import InputLog
                has_photo_msg = " with Proof of Delivery photo attached" if photo else ""
                InputLog.log(
                    user=request.user,
                    module='Delivery & Logistics',
                    action='updated',
                    target_entity=f"Order #{delivery.order.order_number}",
                    details=f"Drop-off completed and marked DELIVERED by Courier {rider.name}{has_photo_msg}."
                )
            except Exception:
                pass

            messages.success(request, f'Order #{delivery.order.order_number} marked as DELIVERED! Proof of delivery recorded.')
    return redirect('sales:rider_portal')


@login_required
def rider_portal_duty_toggle(request):
    """Toggle online / offline duty status by rider."""
    rider = get_rider_profile(request.user)
    if not rider:
        return redirect('sales:rider_portal')

    if request.method == 'POST':
        if rider.status == Rider.Status.OFF_DUTY:
            rider.status = Rider.Status.AVAILABLE
            messages.success(request, 'You are now ONLINE and available for delivery dispatches!')
        else:
            rider.status = Rider.Status.OFF_DUTY
            messages.info(request, 'You are now OFF DUTY.')
        rider.save(update_fields=['status', 'updated_at'])
    return redirect('sales:rider_portal')


