import shutil
import tempfile
from datetime import timedelta

from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from app.models import ClassificationUser, Solution, Study, User
from app.tests.test_manage import client_for, make_zip

MEDIA = tempfile.mkdtemp()

LABELS = {
    "left": {"text": "No", "icon": None, "color": None},
    "right": {"text": "Yes", "icon": None, "color": None},
    "up": None, "down": None,
}


@override_settings(MEDIA_ROOT=MEDIA)
class AdminUi(TestCase):
    """Backing endpoints of the admin pages (UI designer, dataset overview, user manager) and of the grid view."""

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.admin = User.objects.create_user(username="manager", password="x", is_staff=True, is_superuser=True)
        self.reviewer = User.objects.create_user(username="reviewer", password="x")
        self.api = client_for(self.admin)
        self.rapi = client_for(self.reviewer)

    def make_study(self, files=("a.png", "b.png", "c.png"), solution=None):
        dataset = self.api.post("/v1/datasets/", {
            "title": "crops", "archive": SimpleUploadedFile("crops.zip", make_zip(files)),
        }, format="multipart").json()
        ui = self.api.post("/v1/uis/", {"title": "mf", "labels": LABELS}, format="json").json()
        now = timezone.now()
        study = self.api.post("/v1/studies/", {
            "title": "batch", "pub_date": now.isoformat(), "end_date": (now + timedelta(days=1)).isoformat(),
            "anonymous": False, "dataset": dataset["id"], "ui": ui["id"],
        }, format="json").json()
        if solution:
            Solution.objects.create(study_id=study["id"], archive="x.zip", config=solution)
        return dataset, ui, study

    # --- UI designer
    def test_ui_can_be_edited(self):
        ui = self.api.post("/v1/uis/", {"title": "a", "labels": LABELS}, format="json").json()
        r = self.api.patch(f"/v1/uis/{ui['id']}/", {
            "pixelated": False, "default_scale": 250, "postpone": "up",
            "labels": {**LABELS, "up": {"text": "Later", "icon": "mdi-clock", "color": "orange"}},
        }, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        body = self.api.get(f"/v1/uis/{ui['id']}/").json()
        self.assertEqual((body["pixelated"], body["default_scale"], body["postpone"]), (False, 250, "up"))
        self.assertEqual(body["labels"]["up"]["text"], "Later")

    def test_ui_validation(self):
        ui = self.api.post("/v1/uis/", {"title": "a", "labels": LABELS}, format="json").json()
        url = f"/v1/uis/{ui['id']}/"
        self.assertEqual(self.api.patch(url, {"postpone": "down"}, format="json").status_code, 400)  # no label there
        empty = {"left": None, "right": None, "up": None, "down": None}
        self.assertEqual(self.api.patch(url, {"labels": empty}, format="json").status_code, 400)
        self.assertEqual(self.api.patch(url, {"default_scale": 5}, format="json").status_code, 400)
        self.assertEqual(self.rapi.patch(url, {"title": "x"}, format="json").status_code, 403)

    def test_ui_counts_studies(self):
        _, ui, _ = self.make_study()
        self.assertEqual(self.api.get(f"/v1/uis/{ui['id']}/").json()["study_count"], 1)

    # --- dataset overview
    def test_dataset_summary_and_files(self):
        dataset, _, _ = self.make_study(solution={"a.png": {"text": "mitosis", "choice": "right"}})
        summary = self.api.get("/v1/datasets/summary/").json()
        self.assertEqual((summary[0]["study_count"], summary[0]["solution_count"], summary[0]["file_count"]), (1, 1, 3))
        self.assertNotIn("file_list", summary[0])

        url = f"/v1/datasets/{dataset['id']}/files/"
        everything = self.api.get(url).json()
        self.assertEqual(everything["total"], 3)
        self.assertEqual(everything["files"][0]["solution_text"], "mitosis")
        self.assertEqual(everything["files"][0]["studies"], ["batch"])

        with_solution = self.api.get(url, {"solutions": "with"}).json()
        self.assertEqual([f["name"] for f in with_solution["files"]], ["a.png"])
        without = self.api.get(url, {"solutions": "without", "limit": 1, "offset": 1}).json()
        self.assertEqual((without["total"], [f["name"] for f in without["files"]]), (2, ["c.png"]))
        self.assertEqual(self.api.get(url, {"q": "B."}).json()["total"], 1)
        self.assertEqual(self.api.get(url, {"solutions": "bogus"}).status_code, 400)
        self.assertEqual(self.api.get(url, {"limit": "x"}).status_code, 400)
        self.assertEqual(self.rapi.get(url).status_code, 403)

    # --- user manager
    def test_user_manager(self):
        group = Group.objects.create(name="experts")
        r = self.api.post("/v1/users/", {"username": "new", "password": "secret1", "groups": [group.id]}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["group_names"], ["experts"])
        self.assertNotIn("password", r.json())
        self.assertTrue(User.objects.get(username="new").check_password("secret1"))

        uid = r.json()["id"]
        r = self.api.patch(f"/v1/users/{uid}/", {"is_active": False, "password": "another1", "groups": []}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        user = User.objects.get(pk=uid)
        self.assertFalse(user.is_active)
        self.assertTrue(user.check_password("another1"))
        self.assertEqual(user.groups.count(), 0)

        self.assertEqual(self.rapi.get("/v1/users/").status_code, 403)
        self.assertEqual(APIClient().get("/v1/users/").status_code, 403)

    def test_user_manager_protects_self_and_duplicates(self):
        r = self.api.patch(f"/v1/users/{self.admin.id}/", {"is_staff": False}, format="json")
        self.assertEqual(r.status_code, 400)
        r = self.api.post("/v1/users/", {"username": "reviewer"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_user_activity(self):
        _, _, study = self.make_study()
        ClassificationUser.objects.create(date=timezone.now(), user=self.reviewer, study_id=study["id"],
                                          file="a.png", choice="left", index=0)
        rows = {u["username"]: u for u in self.api.get("/v1/users/").json()}
        self.assertEqual(rows["reviewer"]["classified"], 1)
        self.assertEqual(rows["manager"]["classified"], 0)

    # --- grid
    def test_grid_bulk_and_current(self):
        _, _, study = self.make_study()
        sid = study["id"]
        r = self.rapi.post("/v1/classify/bulk/", {"study": sid, "items": [
            {"index": 0, "choice": "left"}, {"index": 2, "choice": "right"}, {"index": 0, "choice": "right"},
        ]}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(ClassificationUser.objects.filter(study_id=sid).count(), 2)  # duplicate index collapsed

        self.rapi.post("/v1/classify/bulk/", {"study": sid, "items": [{"index": 2, "choice": "left"}]}, format="json")
        current = self.rapi.get(f"/v1/classify/{sid}/all/").json()["choices"]
        self.assertEqual(current, [{"index": 0, "choice": "right"}, {"index": 2, "choice": "left"}])
        # other users do not see them
        self.assertEqual(self.api.get(f"/v1/classify/{sid}/all/").json()["choices"], [])

    def test_grid_bulk_rejects_bad_input_atomically(self):
        _, _, study = self.make_study()
        sid = study["id"]
        r = self.rapi.post("/v1/classify/bulk/", {"study": sid, "items": [
            {"index": 0, "choice": "left"}, {"index": 3, "choice": "left"},
        ]}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(ClassificationUser.objects.count(), 0)
        for bad in ([], [{"index": 0, "choice": "sideways"}]):
            r = self.rapi.post("/v1/classify/bulk/", {"study": sid, "items": bad}, format="json")
            self.assertEqual(r.status_code, 400)

    # --- study results (admin)
    def test_study_progress_has_answers_per_reviewer(self):
        _, _, study = self.make_study()
        sid = study["id"]
        for index, name, choice in [(0, "b.png", "left"), (0, "b.png", "right"), (1, "a.png", "left")]:
            ClassificationUser.objects.create(date=timezone.now(), user=self.reviewer, study_id=sid,
                                              file=name, choice=choice, index=index)
        progress = self.api.get(f"/v1/studies/{sid}/progress/").json()
        reviewer = next(r for r in progress["reviewers"] if r["username"] == "reviewer")
        # the superseded first answer for index 0 does not count
        self.assertEqual({a["choice"]: a["count"] for a in reviewer["answers"]}, {"left": 1, "right": 1})
        self.assertEqual(reviewer["classified"], 2)

    def test_study_answers(self):
        _, _, study = self.make_study()
        sid = study["id"]
        other = User.objects.create_user(username="annotator")
        for user, index, name, choice in [(self.reviewer, 0, "b.png", "left"), (self.reviewer, 1, "a.png", "right"),
                                          (other, 1, "a.png", "left"), (other, 2, "c.png", "right")]:
            ClassificationUser.objects.create(date=timezone.now(), user=user, study_id=sid,
                                              file=name, choice=choice, index=index)
        url = f"/v1/studies/{sid}/answers/"
        page = self.api.get(url).json()
        self.assertEqual(page["total"], 4)
        # by image index, then by user name
        self.assertEqual([(a["index"], a["username"]) for a in page["answers"]],
                         [(0, "reviewer"), (1, "annotator"), (1, "reviewer"), (2, "annotator")])
        self.assertEqual(page["answers"][0]["dataset_index"], 1)  # b.png

        mine = self.api.get(url, {"user": str(other.id)}).json()
        self.assertEqual([a["file"] for a in mine["answers"]], ["a.png", "c.png"])
        only = self.api.get(url, {"choice": "right", "limit": 1, "offset": 1}).json()
        self.assertEqual((only["total"], only["answers"][0]["label"]), (2, "Yes"))

        self.assertEqual(self.api.get(url, {"choice": "x"}).status_code, 400)
        self.assertEqual(self.api.get(url, {"user": "x"}).status_code, 400)
        self.assertEqual(self.api.get(url, {"limit": "x"}).status_code, 400)
        self.assertEqual(self.rapi.get(url).status_code, 403)

    # --- images swiped past without a stored answer
    def swiped_through_with_gaps(self):
        """Three images; the reviewer's swiping reached the end (position 3), but index 1 has no answer."""
        _, _, study = self.make_study()
        for index in (0, 2):
            ClassificationUser.objects.create(date=timezone.now(), user=self.reviewer, study_id=study["id"],
                                              file=f"x{index}.png", choice="left", index=index)
        return study["id"]

    def test_progress_reports_skipped_images(self):
        sid = self.swiped_through_with_gaps()
        reviewer = next(r for r in self.api.get(f"/v1/studies/{sid}/progress/").json()["reviewers"] if r["username"] == "reviewer")
        self.assertEqual((reviewer["classified"], reviewer["position"], reviewer["skipped"], reviewer["complete"]), (2, 3, 1, False))

    def test_unanswered_images_of_a_reviewer(self):
        sid = self.swiped_through_with_gaps()
        url = f"/v1/studies/{sid}/unanswered/"
        page = self.api.get(url, {"user": str(self.reviewer.id)}).json()
        self.assertEqual((page["total"], page["position"]), (1, 3))
        self.assertEqual([(i["index"], i["skipped"]) for i in page["images"]], [(1, True)])
        # the file is the one the reviewer saw at that position (their own shuffle)
        from app import util
        seen = util.deterministic_shuffle(["a.png", "b.png", "c.png"], util.seed_from(self.reviewer, "-", sid))
        self.assertEqual(page["images"][0]["file"], seen[1])

        # a reviewer who has not started has nothing 'skipped', but everything unanswered
        other = User.objects.create_user(username="other")
        self.assertEqual(self.api.get(url, {"user": str(other.id)}).json()["total"], 0)
        self.assertEqual(self.api.get(url, {"user": str(other.id), "scope": "all"}).json()["total"], 3)

        self.assertEqual(self.api.get(url).status_code, 400)
        self.assertEqual(self.api.get(url, {"user": str(self.reviewer.id), "scope": "x"}).status_code, 400)
        self.assertEqual(self.rapi.get(url, {"user": str(self.reviewer.id)}).status_code, 403)

    def test_reviewer_sees_answered_count_and_skipped_images(self):
        sid = self.swiped_through_with_gaps()
        # the study list only shows studies open to the user: make it one
        group = Group.objects.create(name="experts")
        self.reviewer.groups.add(group)
        Study.objects.filter(pk=sid).update(group=group)
        listed = next(s for s in self.rapi.get("/v1/studies/").json() if s["id"] == sid)
        # swiping stopped at the end, but only two images have an answer
        self.assertEqual((listed["index"], listed["answered"], listed["length"]), (3, 2, 3))

        self.assertEqual(self.rapi.get(f"/v1/studies/{sid}/skipped/").json(), {"images": [1]})
        # nothing to offer once it is answered
        self.rapi.post("/v1/classify/", {"study": sid, "choice": "right", "index": 1}, format="json")
        self.assertEqual(self.rapi.get(f"/v1/studies/{sid}/skipped/").json(), {"images": []})
