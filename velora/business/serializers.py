from rest_framework import serializers
from rest_framework.validators import UniqueTogetherValidator

from .media import MediaImageField
from .mixins import owned_businesses
from .models import Business, Service, BusinessStaff


class OwnedBusinessField(serializers.PrimaryKeyRelatedField):
    """A ``business`` field that only accepts businesses the requester owns."""

    def get_queryset(self):
        request = self.context.get("request")
        return owned_businesses(getattr(request, "user", None))


class BusinessSerializers(serializers.ModelSerializer):

    business_category_label = serializers.CharField(
        source="get_business_category_display", read_only=True
    )
    # Always a full https address, so the logo shows on every page of the Vercel site.
    business_logo = MediaImageField(required=False, allow_null=True)
    # Shown on the owner's "Select a business" cards.
    service_count = serializers.SerializerMethodField()

    class Meta:
        model = Business
        fields = [
            "id",
            "business_name",
            "slug",
            "business_description",
            "business_category",
            "business_category_label",
            "whatsapp_number",
            "business_email",
            "business_logo",
            "number_of_service_users",
            "service_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]
        extra_kwargs = {"slug": {"required": False, "validators": []}}

    def get_service_count(self, obj) -> int:
        # The owner's list view annotates this; other callers fall back to a count.
        annotated = getattr(obj, "service_count", None)
        return annotated if annotated is not None else obj.services.count()
    def validate_business_logo(self, value):
        from .logos import shrink_logo

        return shrink_logo(value)

    def validate_slug(self, value):
        from .slugs import validate_slug_format

        value = (value or "").strip().lower()
        if not value:
            return value
        error = validate_slug_format(value)
        if error:
            raise serializers.ValidationError(error)
        clash = Business.objects.filter(slug=value)
        if self.instance:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError("This link is already taken. Try adding your area, e.g. glow-salon-westlands.")
        return value

    def validate(self, attrs):
        # The model has a unique constraint on (owner, name, category); the owner is
        # set by the view, so DRF cannot check it for us. Check it here so users get
        # a friendly 400 instead of a database error.
        request = self.context.get("request")
        name = attrs.get("business_name", getattr(self.instance, "business_name", None))
        category = attrs.get("business_category", getattr(self.instance, "business_category", None))
        if request and name and category:
            clash = Business.objects.filter(
                business_owner=request.user,
                business_name__iexact=name,
                business_category=category,
            )
            if self.instance:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                raise serializers.ValidationError(
                    {"business_name": ["You already have a business with this name in this category."]}
                )
        return attrs


class ServiceSerializer(serializers.ModelSerializer):

    business = OwnedBusinessField()
    business_category = serializers.CharField(read_only=True)

    class Meta:
        model = Service
        fields = [
            "id",
            "business",
            "service_name",
            "service_description",
            "price",
            "duration_minutes",
            "buffer_before_minutes",
            "buffer_after_minutes",
            "deposit_amount",
            "resource",
            "is_available",
            "business_category",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at", "business_category"]
        validators = [
            UniqueTogetherValidator(
                queryset=Service.objects.all(),
                fields=["business", "service_name"],
                message="A service with this name already exists for this business.",
            )
        ]

    def validate_duration_minutes(self, value):
        if value < 5:
            raise serializers.ValidationError("A service must last at least 5 minutes.")
        return value

    def validate_price(self, value):
        if value < 0:
            raise serializers.ValidationError("Price cannot be negative.")
        return value

    def validate(self, attrs):
        business = attrs.get("business", getattr(self.instance, "business", None))
        resource = attrs.get("resource")
        if resource is not None and business is not None and resource.business_id != business.id:
            raise serializers.ValidationError({"resource": ["This resource belongs to another business."]})
        return attrs


class BusinessStaffSerializer(serializers.ModelSerializer):

    business = OwnedBusinessField()
    business_category = serializers.CharField(source="business.business_category", read_only=True)
    skills = serializers.PrimaryKeyRelatedField(
        many=True, required=False, queryset=Service.objects.all()
    )

    class Meta:
        model = BusinessStaff
        fields = [
            "id",
            "business",
            "staff_name",
            "staff_email",
            "staff_phone",
            "id_number",
            "skills",
            "is_available",
            "whatsapp_alerts",
            "schedule_link",
            "business_category",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "business_category", "schedule_link", "created_at", "updated_at"]

    schedule_link = serializers.SerializerMethodField()

    def get_schedule_link(self, obj):
        """The staff member's private "my bookings" page. Only owners ever see it."""
        from django.conf import settings
        return f"{settings.FRONTEND_URL}/team/{obj.schedule_token}"

    def validate_staff_phone(self, value):
        from customers.phones import normalize_phone
        value = (value or "").strip()
        if not value:
            return ""
        phone = normalize_phone(value)
        if not phone:
            raise serializers.ValidationError("Enter a phone number with its country code, e.g. +254 712 345 678.")
        return phone

    def validate(self, attrs):
        business = attrs.get("business", getattr(self.instance, "business", None))
        for service in attrs.get("skills", []):
            if business is not None and service.business_id != business.id:
                raise serializers.ValidationError({"skills": ["Every skill must be a service of this business."]})

        # Friendly duplicate checks for the two unique constraints.
        for field, label in (("staff_email", "email"), ("id_number", "ID number")):
            value = attrs.get(field)
            if business is not None and value:
                clash = BusinessStaff.objects.filter(business=business, **{field: value})
                if self.instance:
                    clash = clash.exclude(pk=self.instance.pk)
                if clash.exists():
                    raise serializers.ValidationError({field: [f"A staff member with this {label} already exists."]})
        return attrs
