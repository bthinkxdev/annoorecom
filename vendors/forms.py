"""Forms for vendor registration, login, store settings and staff vendor management."""

from __future__ import annotations

from decimal import Decimal

from django import forms
from django.contrib.auth.password_validation import validate_password
from django.db.models import Q

from catalog.models import Category, Product
from core.forms import ArabicFieldsMixin
from core.models import Emirate
from core.validators import normalize_uae_mobile
from finance.models import CommissionType
from vendors.models import Vendor

IMAGE_MAX_BYTES = 3 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}


def _validate_image(upload):
    """File-upload validation: type, size and that Pillow can actually open it."""
    if not upload or not hasattr(upload, "content_type"):
        return upload
    if upload.content_type not in ALLOWED_IMAGE_TYPES:
        raise forms.ValidationError("Upload a JPEG, PNG or WebP image.")
    if upload.size > IMAGE_MAX_BYTES:
        raise forms.ValidationError("Image must be 3 MB or smaller.")
    return upload


class _Styled(forms.Form):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            w = field.widget
            css = w.attrs.get("class", "")
            w.attrs["class"] = (css + (" form-check-input" if isinstance(w, forms.CheckboxInput) else " form-control")).strip()


class VendorRegistrationForm(_Styled):
    """All three registration steps validated together; the page presents them as a stepper."""

    # step 1 — vendor details
    business_name = forms.CharField(max_length=200, label="Vendor / business name")
    contact_name = forms.CharField(max_length=150, label="Contact person's name")
    email = forms.EmailField(label="Email address")
    phone = forms.CharField(max_length=20, label="Mobile number", help_text="UAE mobile, e.g. 50 123 4567")
    # step 2 — account
    password1 = forms.CharField(widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}), label="Create password")
    password2 = forms.CharField(widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}), label="Confirm password")
    # step 3 — store
    store_name = forms.CharField(max_length=150, label="Store name")
    emirate = forms.ChoiceField(choices=[("", "Select emirate")] + list(Emirate.choices), label="Emirate")
    city = forms.CharField(max_length=120, required=False, label="City / area")
    description = forms.CharField(widget=forms.Textarea(attrs={"rows": 3}), required=False, label="Store description")
    logo = forms.ImageField(required=False, label="Store logo")
    banner = forms.ImageField(required=False, label="Store banner (optional)")

    STEP_FIELDS = {
        1: ("business_name", "contact_name", "email", "phone"),
        2: ("password1", "password2"),
        3: ("store_name", "emirate", "city", "description", "logo", "banner"),
    }

    def clean_phone(self):
        phone = self.cleaned_data["phone"]
        if not normalize_uae_mobile(phone):
            raise forms.ValidationError("Enter a valid UAE mobile number.")
        return phone

    def clean_logo(self):
        return _validate_image(self.cleaned_data.get("logo"))

    def clean_banner(self):
        return _validate_image(self.cleaned_data.get("banner"))

    def clean(self):
        cleaned = super().clean()
        p1, p2 = cleaned.get("password1"), cleaned.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "Passwords do not match.")
        elif p1:
            try:
                validate_password(p1)
            except forms.ValidationError as exc:
                self.add_error("password1", exc)
        return cleaned

    def first_error_step(self) -> int:
        for step, names in self.STEP_FIELDS.items():
            if any(n in self.errors for n in names):
                return step
        return 1


class _MultiplePhotoInput(forms.FileInput):
    allow_multiple_selected = True


class _PhotosField(forms.ImageField):
    """One or more product photos; cleans to a list, each file validated like any other image upload."""

    def __init__(self, *, max_photos: int, **kwargs):
        self.max_photos = max_photos
        kwargs.setdefault("widget", _MultiplePhotoInput(attrs={"accept": "image/*"}))
        super().__init__(**kwargs)

    def clean(self, data, initial=None):
        files = list(data) if isinstance(data, (list, tuple)) else [data] if data else []
        if not files:
            if self.required:
                raise forms.ValidationError(self.error_messages["required"], code="required")
            return []
        if len(files) > self.max_photos:
            raise forms.ValidationError(f"You can add up to {self.max_photos} photos.")
        clean_one = super().clean
        return [_validate_image(clean_one(upload, initial)) for upload in files]


class QuickProductForm(_Styled):
    """
    Add or edit a product in four fields (photos, name, price, stock); everything else is optional.
    Staff (``ask_vendor=True``) also pick the store; for a vendor the store is never read from the request.

    When editing (``product`` given), ``cleaned_data["photos"]`` is the product's new photo list in display
    order: kept ``ProductImage`` rows and newly uploaded files. The page sends that order as ``photo_order``
    ("e<image id>" or "n<upload index>"); without it, existing photos are kept and uploads are appended.
    """

    MAX_PHOTOS = 8

    image = _PhotosField(
        max_photos=MAX_PHOTOS, label="Photos", error_messages={"required": "Add a photo of the product."},
    )
    name = forms.CharField(label="Product name", max_length=255)
    price = forms.DecimalField(label="Price (AED)", min_value=Decimal("0.01"), max_digits=12, decimal_places=2)
    stock_quantity = forms.IntegerField(label="Stock", min_value=0, max_value=1_000_000)
    # optional extras
    mrp = forms.DecimalField(
        label="Original price (AED)", required=False, min_value=Decimal("0.01"), max_digits=12, decimal_places=2,
        help_text="Shown struck through when higher than the price.",
    )
    category = forms.ModelChoiceField(
        queryset=Category.objects.none(), required=False, empty_label="Choose later", label="Category",
    )
    sku = forms.CharField(label="SKU", required=False, max_length=64, help_text="Left blank, one is generated.")
    name_ar = forms.CharField(
        label="Product name in Arabic", required=False, max_length=255,
        widget=forms.TextInput(attrs={"dir": "rtl", "lang": "ar", "autocomplete": "off"}),
        help_text="Shown to customers browsing in Arabic. Leave empty to show the English name.",
    )

    def __init__(self, *args, ask_vendor: bool = False, product: Product | None = None, **kwargs):
        if product is not None:
            kwargs["initial"] = {
                "vendor": product.vendor_id, "name": product.name, "name_ar": product.name_ar, "price": product.base_price,
                "stock_quantity": product.stock_quantity, "category": product.category_id, "sku": product.sku,
                # only a real discount is shown; otherwise the original price simply follows the price
                "mrp": product.mrp if product.mrp > product.base_price else None,
            }
        super().__init__(*args, **kwargs)
        self.product = product
        self.existing_photos = list(product.images.order_by("display_order", "pk")) if product else []
        self.max_photos = max(self.MAX_PHOTOS, len(self.existing_photos))
        self.has_variants = product is not None and product.variants.exists()
        if self.has_variants:                       # price and stock belong to the variants
            for name in ("price", "stock_quantity", "mrp"):
                del self.fields[name]
        if product is not None:
            self.fields["image"].required = False
        if ask_vendor:
            self.fields["vendor"] = forms.ModelChoiceField(
                queryset=Vendor.objects.order_by("store_name"), empty_label="Choose a store", label="Store",
                widget=forms.Select(attrs={"class": "form-select"}),
                error_messages={"required": "Choose the store this product belongs to."},
            )
        categories = Q(is_active=True)
        if product is not None:
            categories |= Q(pk=product.category_id)
        self.fields["category"].queryset = Category.objects.filter(categories).order_by("name")
        self.fields["category"].widget.attrs["class"] = "form-select"
        self.fields["name"].widget.attrs.update(autocomplete="off", enterkeyhint="next")
        if not self.has_variants:
            self.fields["price"].widget.attrs.update(inputmode="decimal", enterkeyhint="next")
            self.fields["stock_quantity"].widget.attrs.update(inputmode="numeric", enterkeyhint="done")
            self.fields["mrp"].widget.attrs["inputmode"] = "decimal"

    def clean_sku(self):
        sku = self.cleaned_data["sku"].strip()
        others = Product.objects.all() if self.product is None else Product.objects.exclude(pk=self.product.pk)
        if sku and others.filter(sku__iexact=sku).exists():
            raise forms.ValidationError("This SKU is already used.")
        return sku

    def clean(self):
        cleaned = super().clean()
        price, mrp = cleaned.get("price"), cleaned.get("mrp")
        if price is not None and mrp is not None and mrp < price:
            self.add_error("mrp", "Original price can't be lower than the price.")
        if self.product is not None and "image" in cleaned:
            cleaned["photos"] = self._ordered_photos(cleaned["image"])
        return cleaned

    def _ordered_photos(self, uploads):
        order = self.data.get("photo_order")
        if order is None:
            photos = [*self.existing_photos, *uploads]
        else:
            available = {f"e{photo.pk}": photo for photo in self.existing_photos}
            available.update({f"n{index}": upload for index, upload in enumerate(uploads)})
            tokens = [token for token in order.split(",") if token]
            if len(tokens) != len(set(tokens)) or any(token not in available for token in tokens):
                self.add_error("image", "The photos have changed since this page was opened. Please reload and try again.")
                return []
            photos = [available[token] for token in tokens]
        if self.existing_photos and not photos:
            self.add_error("image", "Keep at least one photo of the product.")
        elif len(photos) > self.max_photos:
            self.add_error("image", f"You can have up to {self.max_photos} photos.")
        return photos


class VendorLoginForm(_Styled):
    identifier = forms.CharField(label="Email or mobile number")
    password = forms.CharField(widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))
    remember_me = forms.BooleanField(required=False, label="Remember me")


class SetPasswordForm(_Styled):
    password1 = forms.CharField(widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}), label="Create password")
    password2 = forms.CharField(widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}), label="Confirm password")

    def clean(self):
        cleaned = super().clean()
        p1, p2 = cleaned.get("password1"), cleaned.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "Passwords do not match.")
        elif p1:
            try:
                validate_password(p1)
            except forms.ValidationError as exc:
                self.add_error("password1", exc)
        return cleaned


class StoreSettingsForm(ArabicFieldsMixin, forms.ModelForm):
    """Vendor-editable store identity and selling rules."""

    class Meta:
        model = Vendor
        fields = [
            "store_name",
            "store_name_ar",
            "emirate",
            "city",
            "description",
            "description_ar",
            "logo",
            "banner",
            "store_email",
            "store_phone",
            "whatsapp_number",
            "allow_marketplace_listing",
            "delivery_charge",
            "charges_vat",
            "prices_include_vat",
        ]
        labels = {"charges_vat": "My business is VAT registered (add VAT to orders)"}
        widgets = {"description": forms.Textarea(attrs={"rows": 4}), "description_ar": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            w = field.widget
            css = w.attrs.get("class", "")
            w.attrs["class"] = (css + (" form-check-input" if isinstance(w, forms.CheckboxInput) else " form-control")).strip()

    def clean_delivery_charge(self):
        value = self.cleaned_data["delivery_charge"]
        if value < 0 or value > 1000:
            raise forms.ValidationError("Delivery charge must be between AED 0 and AED 1,000. Use 0 for free delivery.")
        return value

    def clean_logo(self):
        return _validate_image(self.cleaned_data.get("logo"))

    def clean_banner(self):
        return _validate_image(self.cleaned_data.get("banner"))


class StaffVendorForm(_Styled):
    """Staff 'Add New Vendor' form (PRD §5.2)."""

    business_name = forms.CharField(max_length=200, label="Vendor / business name")
    contact_name = forms.CharField(max_length=150, label="Contact person")
    phone = forms.CharField(max_length=20, label="Mobile number")
    email = forms.EmailField()
    store_name = forms.CharField(max_length=150)
    emirate = forms.ChoiceField(choices=[("", "Select emirate")] + list(Emirate.choices))
    city = forms.CharField(max_length=120, required=False, label="City / area")
    description = forms.CharField(widget=forms.Textarea(attrs={"rows": 3}), required=False)
    logo = forms.ImageField(required=False)
    banner = forms.ImageField(required=False)
    commission_type = forms.ChoiceField(choices=CommissionType.choices, initial=CommissionType.PERCENT, required=False)
    commission_rate = forms.DecimalField(
        required=False, min_value=0, max_digits=10, decimal_places=4, label="Commission rate",
        help_text="Percent (e.g. 10 = 10%) or AED per unit. Optional here, but must be set before the vendor can be approved.",
    )

    def __init__(self, *args, can_set_commission: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        if not can_set_commission:  # commission is a Super Admin decision
            del self.fields["commission_type"], self.fields["commission_rate"]

    def clean_phone(self):
        phone = self.cleaned_data["phone"]
        if not normalize_uae_mobile(phone):
            raise forms.ValidationError("Enter a valid UAE mobile number.")
        return phone

    def clean_logo(self):
        return _validate_image(self.cleaned_data.get("logo"))

    def clean_banner(self):
        return _validate_image(self.cleaned_data.get("banner"))


class VendorAdminForm(ArabicFieldsMixin, forms.ModelForm):
    """Super Admin / staff edit of a vendor (policy fields included)."""

    class Meta:
        model = Vendor
        fields = [
            "business_name",
            "contact_name",
            "phone",
            "trn",
            "store_name",
            "store_name_ar",
            "description",
            "description_ar",
            "logo",
            "banner",
            "store_email",
            "store_phone",
            "whatsapp_number",
            "emirate",
            "city",
            "is_featured",
            "approval_mode",
            "store_visible",
            "marketplace_enabled",
            "delivery_charge",
            "charges_vat",
            "prices_include_vat",
        ]
        widgets = {"description": forms.Textarea(attrs={"rows": 3}), "description_ar": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, can_set_policy: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        if not can_set_policy:  # only the Super Admin changes approval mode / storefront visibility
            for name in ("approval_mode", "store_visible", "marketplace_enabled"):
                self.fields.pop(name, None)
        for field in self.fields.values():
            w = field.widget
            css = w.attrs.get("class", "")
            if isinstance(w, forms.CheckboxInput):
                w.attrs["class"] = (css + " form-check-input").strip()
            elif isinstance(w, forms.Select):
                w.attrs["class"] = (css + " form-select").strip()
            else:
                w.attrs["class"] = (css + " form-control").strip()


class CollectionForm(ArabicFieldsMixin, forms.ModelForm):
    """A vendor collection: name, optional image, and which of the vendor's own products belong to it."""

    products = forms.ModelMultipleChoiceField(
        queryset=None, required=False, widget=forms.CheckboxSelectMultiple, label="Products in this collection"
    )

    class Meta:
        from catalog.models import Collection as _Collection

        model = _Collection
        fields = ["name", "name_ar", "description", "description_ar", "image", "display_order", "is_active"]
        widgets = {"description": forms.Textarea(attrs={"rows": 3}), "description_ar": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, vendor, **kwargs):
        super().__init__(*args, **kwargs)
        from catalog.models import Product

        self.vendor = vendor
        # a vendor can only ever pick its own products (vendor isolation)
        self.fields["products"].queryset = Product.objects.filter(vendor=vendor).order_by("name")
        if self.instance.pk:
            self.fields["products"].initial = list(self.instance.products.values_list("pk", flat=True))
        for name in ("name", "name_ar", "description", "description_ar", "image", "display_order"):
            self.fields[name].widget.attrs["class"] = "form-control"
        self.fields["is_active"].widget.attrs["class"] = "form-check-input"

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        from django.utils.text import slugify

        slug = slugify(name)
        if not slug:
            raise forms.ValidationError("Enter a name using letters or numbers.")
        from catalog.models import Collection

        clash = Collection.objects.filter(vendor=self.vendor, slug=slug).exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError("You already have a collection with this name.")
        return name

    def clean_image(self):
        return _validate_image(self.cleaned_data.get("image"))

    def save(self, commit=True):
        from django.utils.text import slugify

        obj = super().save(commit=False)
        obj.vendor = self.vendor
        obj.slug = slugify(obj.name)
        if commit:
            obj.save()
            obj.products.set(self.cleaned_data["products"])
        return obj
