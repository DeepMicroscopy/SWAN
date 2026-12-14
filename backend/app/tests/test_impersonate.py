from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from app.models import ClassificationUser, User
from app.tests.test_admin_ui import LABELS, MEDIA
from app.tests.test_manage import client_for, make_zip

IMPERSONATE = "/v1/auth/impersonate/"
STOP = "/v1/auth/impersonate/stop/"


@override_settings(MEDIA_ROOT=MEDIA)
class Impersonate(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(username="manager", password="x", is_staff=True)
        self.reviewer = User.objects.create_user(username="reviewer", password="x")
        self.session = APIClient()  # a browser: cookie session
        self.assertTrue(self.session.login(username="manager", password="x"))

    def status(self, api=None):
        return (api or self.session).get("/v1/auth/status/").json()

    def start(self, user=None):
        return self.session.post(IMPERSONATE, {"user": str((user or self.reviewer).id)}, format="json")

    def test_admin_views_as_user_and_back(self):
        self.assertIsNone(self.status()["impersonator"])
        r = self.start()
        self.assertEqual(r.status_code, 200, r.content)

        s = self.status()
        self.assertEqual((s["username"], s["staff"], s["impersonator"]), ("reviewer", False, "manager"))
        # the user's view: no staff endpoints
        self.assertEqual(self.session.get("/v1/users/").status_code, 403)
        self.assertEqual(self.session.get("/v1/studies/").status_code, 200)

        r = self.session.post(STOP)
        self.assertEqual(r.status_code, 200, r.content)
        s = self.status()
        self.assertEqual((s["username"], s["staff"], s["impersonator"]), ("manager", True, None))
        self.assertEqual(self.session.get("/v1/users/").status_code, 200)

    def test_only_staff_can_start(self):
        other = User.objects.create_user(username="other", password="x")
        plain = APIClient()
        plain.login(username="reviewer", password="x")
        self.assertEqual(plain.post(IMPERSONATE, {"user": str(other.id)}, format="json").status_code, 403)
        self.assertEqual(APIClient().post(IMPERSONATE, {"user": str(other.id)}, format="json").status_code, 403)
        self.assertEqual(self.status(plain)["impersonator"], None)

    def test_who_can_be_impersonated(self):
        staff = User.objects.create_user(username="staff2", password="x", is_staff=True)
        root = User.objects.create_user(username="root", password="x", is_superuser=True)
        inactive = User.objects.create_user(username="gone", password="x", is_active=False)
        self.assertEqual(self.start(staff).status_code, 403)  # no way to reach other staff / superusers
        r = self.start(root)
        self.assertEqual(r.status_code, 403)
        self.assertIn("superuser", r.json()["detail"])  # says why, e.g. a superuser who is not flagged as staff
        listed = {u["username"]: u for u in self.session.get("/v1/users/").json()}
        self.assertTrue(listed["root"]["is_superuser"] and not listed["root"]["is_staff"])
        self.assertEqual(self.start(inactive).status_code, 400)
        self.assertEqual(self.start(self.admin).status_code, 400)
        self.assertEqual(self.session.post(IMPERSONATE, {"user": "00000000-0000-0000-0000-000000000000"}, format="json").status_code, 404)
        self.assertEqual(self.session.post(IMPERSONATE, {}, format="json").status_code, 400)
        self.assertEqual(self.status()["username"], "manager")  # still the admin after all refusals

    def test_no_nesting(self):
        other = User.objects.create_user(username="other", password="x")
        self.assertEqual(self.start().status_code, 200)
        # the session is the (non-staff) user's now, so the staff check already refuses it
        self.assertEqual(self.start(other).status_code, 403)
        self.assertEqual(self.status()["username"], "reviewer")

    def test_read_only_while_impersonating(self):
        api = client_for(self.admin)
        dataset = api.post("/v1/datasets/", {
            "title": "d", "archive": SimpleUploadedFile("d.zip", make_zip(["a.png", "b.png"])),
        }, format="multipart").json()
        ui = api.post("/v1/uis/", {"title": "u", "labels": LABELS}, format="json").json()
        now = timezone.now()
        study = api.post("/v1/studies/", {
            "title": "s", "pub_date": now.isoformat(), "end_date": (now + timedelta(days=1)).isoformat(),
            "anonymous": False, "dataset": dataset["id"], "ui": ui["id"],
        }, format="json").json()
        body = {"study": study["id"], "choice": "left", "index": 0}

        self.start()
        # reading works (the user's view) ...
        self.assertEqual(self.session.get(f"/v1/studies/{study['id']}/").status_code, 200)
        # ... writing in the user's name does not
        for call in (
            lambda: self.session.post("/v1/classify/", body, format="json"),
            lambda: self.session.post("/v1/classify/bulk/", {"study": study["id"], "items": [{"index": 0, "choice": "left"}]}, format="json"),
            lambda: self.session.post("/v1/auth/info/", {"intro_general": 1}, format="json"),
        ):
            r = call()
            self.assertEqual(r.status_code, 403, r.content)
            self.assertIn("Read-only", r.json()["detail"])
        self.assertEqual(ClassificationUser.objects.count(), 0)
        self.reviewer.refresh_from_db()
        self.assertEqual(self.reviewer.intro_general, 0)

        # the admin's own session writes normally again
        self.session.post(STOP)
        self.assertEqual(self.session.post("/v1/classify/", body, format="json").status_code, 200)
        self.assertEqual(ClassificationUser.objects.get().user_id, self.admin.id)

    def test_last_login_of_the_user_is_not_touched(self):
        before = User.objects.get(pk=self.reviewer.pk).last_login
        self.start()
        self.session.post(STOP)
        self.assertEqual(User.objects.get(pk=self.reviewer.pk).last_login, before)

    def test_stop_needs_an_impersonation(self):
        self.assertEqual(self.session.post(STOP).status_code, 400)
        self.assertEqual(self.status()["username"], "manager")

    def test_logout_ends_everything(self):
        self.start()
        self.assertEqual(self.session.post("/v1/auth/logout/").status_code, 200)
        s = self.status()
        self.assertEqual((s["authenticated"], s["impersonator"]), (False, None))
        # and a new login does not carry the old impersonation over
        self.session.login(username="reviewer", password="x")
        self.assertIsNone(self.status()["impersonator"])

    def test_losing_staff_while_impersonating_does_not_hand_back_the_session(self):
        self.start()
        User.objects.filter(pk=self.admin.pk).update(is_staff=False)
        r = self.session.post(STOP)
        self.assertEqual(r.status_code, 403)
        self.assertFalse(self.status()["authenticated"])
