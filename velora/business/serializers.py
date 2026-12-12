from rest_framework import serializers
from rest_framework.validators import UniqueTogetherValidator

from .media import MediaImageField
from .mixins import owned_businesses
from .models import WorkPhoto, Business, Service, BusinessStaff
from . import types as business_types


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
    # What the business does, in words ("Tattoo & piercing", or the owner's own for "Other").
    business_type_label = serializers.SerializerMethodField()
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
            "business_type",
            "business_type_other",
            "business_type_label",
            "whatsapp_number",
            "business_email",
            "business_logo",
            "number_of_service_users",
            "service_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]
        extra_kwargs = {
            "slug": {"required": False, "validators": []},
            # Picking a type sets the category, so newer sign-ups send only the type.
            "business_category": {"required": False},
        }

    def get_business_type_label(self, obj) -> str:
        return business_types.type_label(obj)

    def validate_business_type_other(self, value):
        return " ".join((value or "").split())[:60]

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
        # Picking a type sets the category. A category changed on its own (older
        # clients) clears a type that no longer belongs to it.
        if "business_category" in attrs and "business_type" not in attrs and self.instance:
            if business_types.category_for(self.instance.business_type) not in (None, attrs["business_category"]):
                attrs["business_type"] = ""
                attrs["business_type_other"] = ""
        business_type = attrs.get("business_type", getattr(self.instance, "business_type", ""))
        if "business_type" in attrs:
            if business_type:
                attrs["business_category"] = business_types.category_for(business_type)
            elif not self.instance and "business_category" not in attrs:
                raise serializers.ValidationError({"business_type": ["Pick what your business does."]})
        other = attrs.get("business_type_other", getattr(self.instance, "business_type_other", ""))
        if business_type == business_types.OTHER and not other:
            raise serializers.ValidationError({"business_type_other": ["Tell us what you do, e.g. \"Dog grooming\"."]})
        if business_type != business_types.OTHER and "business_type" in attrs:
            attrs["business_type_other"] = ""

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


def media_url(request, fieldfile):
    """Absolute URL of an uploaded file ('' when there is none). See business/media.py."""
    from .media import absolute_media_url
    return absolute_media_url(request, fieldfile) or ''


class WorkPhotoSerializer(serializers.ModelSerializer):
    """A photo in the owner's "Our work" catalog.

    Upload with multipart ``image`` (+ ``business``, optional ``caption``/``service``).
    The image itself can't be swapped later: delete the photo and add a new one.
    """

    business = OwnedBusinessField()
    image = serializers.ImageField(write_only=True)
    image_url = serializers.SerializerMethodField()
    thumbnail_url = serializers.SerializerMethodField()
    service_name = serializers.CharField(source="service.service_name", read_only=True, default="")

    class Meta:
        model = WorkPhoto
        fields = [
            "id", "business", "image", "image_url", "thumbnail_url", "width", "height",
            "caption", "service", "service_name", "is_visible", "position", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "width", "height", "position", "created_at", "updated_at"]

    def get_image_url(self, obj):
        return media_url(self.context.get("request"), obj.image)

    def get_thumbnail_url(self, obj):
        return media_url(self.context.get("request"), obj.thumbnail or obj.image)

    def validate_caption(self, value):
        return (value or "").strip()

    def get_fields(self):
        fields = super().get_fields()
        if self.instance is not None:
            # Editing: caption, service and visibility only.
            fields["image"].required = False
            fields["image"].read_only = True
            fields["business"].read_only = True
        return fields

    def validate(self, attrs):
        business = attrs.get("business", getattr(self.instance, "business", None))
        service = attrs.get("service")
        if service is not None and business is not None and service.business_id != business.id:
            raise serializers.ValidationError({"service": ["This service belongs to another business."]})
        return attrs
