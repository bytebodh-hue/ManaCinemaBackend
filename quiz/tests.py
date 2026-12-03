import shutil
import tempfile
from io import BytesIO

import boto3
from botocore.config import Config as BotoConfig
from django.contrib.auth import get_user_model
from django.core.files.storage import storages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from moto import mock_aws
from PIL import Image
from rest_framework.test import APIClient

from .models import DEFAULT_IMAGE_PROMPT, Question

User = get_user_model()
MEDIA = tempfile.mkdtemp()
FS = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


def png(size=(2400, 1600), color=(200, 30, 30)):
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return SimpleUploadedFile("Kattappa.png", buf.getvalue(), content_type="image/png")


def form(**extra):
    data = {
        "level": 1, "movie": "Baahubali", "text": "", "option_a": "Kattappa", "option_b": "Bhallaladeva",
        "option_c": "Bijjaladeva", "option_d": "Sivagami", "correct_option": "A", "coins": 10, "is_active": "on",
    }
    data.update(extra)
    return data


@override_settings(MEDIA_ROOT=MEDIA, STORAGES=FS, R2_BUCKET="", ALLOWED_HOSTS=["testserver"])
class QuestionImageTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.admin = User.objects.create_superuser("admin", "admin@x.com", "pw")
        self.client.force_login(self.admin)

    def add_via_admin(self, **extra):
        return self.client.post("/admin/quiz/question/add/", form(**extra))

    def test_admin_upload_resizes_to_webp_and_sets_prompt(self):
        r = self.add_via_admin(image=png())
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["adminform"].form.errors)
        q = Question.objects.get()
        self.assertEqual(q.text, DEFAULT_IMAGE_PROMPT)
        self.assertTrue(q.image.name.startswith("questions/") and q.image.name.endswith(".webp"))
        with q.image.open() as f, Image.open(f) as img:
            self.assertEqual((img.format, max(img.size)), ("WEBP", 1280))
        # list page and change page render with the thumbnail / preview
        self.assertContains(self.client.get("/admin/quiz/question/"), q.image.url)
        self.assertContains(self.client.get(f"/admin/quiz/question/{q.pk}/change/"), "Current picture")

    def test_question_without_text_or_image_is_rejected(self):
        r = self.add_via_admin()
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Question.objects.exists())

    def test_non_image_rejected(self):
        bad = SimpleUploadedFile("x.png", b"not an image", content_type="image/png")
        r = self.add_via_admin(image=bad)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Question.objects.exists())

    def test_replace_and_delete_remove_old_files(self):
        storage = storages["default"]
        with self.captureOnCommitCallbacks(execute=True):
            self.add_via_admin(image=png())
        q = Question.objects.get()
        first = q.image.name
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(f"/admin/quiz/question/{q.pk}/change/", form(text="Who is this?", image=png(color=(0, 0, 255))))
        q.refresh_from_db()
        self.assertNotEqual(q.image.name, first)
        self.assertFalse(storage.exists(first))
        second = q.image.name
        with self.captureOnCommitCallbacks(execute=True):
            Question.objects.all().delete()  # bulk delete, like the admin action
        self.assertFalse(storage.exists(second))

    def test_api_returns_image_url_for_unlocked_levels_only(self):
        self.add_via_admin(image=png())
        Question.objects.create(level=2, movie="RRR", text="Q2", option_a="a", option_b="b", option_c="c", option_d="d", correct_option="A")
        q3 = Question(level=3, movie="Eega", text="", option_a="a", option_b="b", option_c="c", option_d="d", correct_option="A")
        q3.image = png()
        q3.save()
        player = User.objects.create_user("p@x.com", "p@x.com", "Pw#123456")
        api = APIClient()
        api.force_authenticate(player)
        levels = api.get("/api/levels/").data["levels"]
        self.assertTrue(levels[0]["image"].startswith("http://testserver/media/questions/"))
        self.assertIsNone(levels[1].get("image"))  # locked: no question, no image
        self.assertNotIn("image", levels[2])
        r = api.post("/api/levels/1/answer/", {"option": 0}, format="json")
        self.assertTrue(r.data["correct"])


@mock_aws
class R2StorageTests(TestCase):
    """The R2 settings block, against a mocked S3 API."""

    def test_upload_goes_to_bucket_folder_and_public_url(self):
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="byte-bodh")
        options = {
            "bucket_name": "byte-bodh", "access_key": "k", "secret_key": "s", "region_name": "us-east-1",
            "signature_version": "s3v4", "location": "mana-cinema", "custom_domain": "pub-123.r2.dev",
            "url_protocol": "https:", "querystring_auth": False, "default_acl": None, "file_overwrite": False,
            "object_parameters": {"CacheControl": "public, max-age=31536000, immutable"},
            "client_config": BotoConfig(request_checksum_calculation="when_required", response_checksum_validation="when_required"),
        }
        r2 = {"default": {"BACKEND": "storages.backends.s3.S3Storage", "OPTIONS": options}, "staticfiles": FS["staticfiles"]}
        with override_settings(STORAGES=r2):  # Django rebuilds its storages on this change
            q = Question(level=9, movie="Pushpa", text="", option_a="a", option_b="b", option_c="c", option_d="d", correct_option="A")
            q.image = png()
            q.full_clean()
            q.save()
            key = f"mana-cinema/{q.image.name}"
            obj = boto3.client("s3", region_name="us-east-1").head_object(Bucket="byte-bodh", Key=key)
            self.assertEqual(obj["ContentType"], "image/webp")
            self.assertEqual(obj["CacheControl"], "public, max-age=31536000, immutable")
            self.assertEqual(q.image.url, f"https://pub-123.r2.dev/{key}")
            self.assertEqual(q.text, DEFAULT_IMAGE_PROMPT)
