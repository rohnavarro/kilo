import json
import unittest
from datetime import datetime, timezone

from lift_server import panel_token, read_token
import test_lift_server
from test_lift_server import SECRET

TOKEN = panel_token(SECRET)
SWIFT = 978307200


def at(day, time="12:00"):
    """A Swift date from a UTC time."""
    return datetime.fromisoformat(f"{day}T{time}:00+00:00").timestamp() - SWIFT


def plan(name, exercises=(), weekdays=None):
    body = {"id": name, "name": name, "exercises": list(exercises)}
    return body if weekdays is None else {**body, "weekdays": weekdays}


def workout(title, day, exercises=(), time="12:00"):
    return json.dumps({"title": title, "startedAt": at(day, time), "endedAt": at(day, time) + 3600,
                       "exercises": [{"name": name, "sets": sets} for name, sets in exercises]})


def meal(day, time, grams):
    return {"at": at(day, time), "meal": "lunch", "grams": grams,
            "food": {"name": "Rice", "per100g": {"kcal": 200, "protein": 10, "carbs": 40, "fat": 1}}}


def night(day, hours, score):
    return {"night": {"day": day, "asleep": hours * 3600}, "score": score}


class PanelTest(unittest.TestCase):
    # The server and its helpers, without running ServerTest's own tests again.
    server = test_lift_server.ServerTest
    setUp, call, get, put, estimate, put_day = server.setUp, server.call, server.get, server.put, server.estimate, server.put_day
    del server

    # Thursday 2026-12-17, 12:00 in São Paulo, with the real rules (no test period).
    def panel(self):
        status, header, body = self.get(f"/{TOKEN}/panel")
        self.assertEqual(status, 200)
        self.assertEqual(header("Content-Type"), "application/json")
        return body, json.loads(body)

    def store(self, name, body):
        self.assertEqual(self.put(name, body if isinstance(body, str) else json.dumps(body)), 204)

    def test_the_token_opens_only_the_panel(self):
        self.assertNotIn(TOKEN, (SECRET, read_token(SECRET)))
        self.store("my-foods.json", [])
        for path in (f"/{TOKEN}", f"/{TOKEN}/", f"/{TOKEN}/data", f"/{TOKEN}/today", f"/{TOKEN}/my-foods.json",
                     f"/{TOKEN}/panel/", f"/{read_token(SECRET)}/panel", f"/{SECRET}/panel"):
            self.assertEqual(self.get(path)[0], 404, path)
        self.assertEqual(self.put("payload.json", "{}", secret=TOKEN), 404)
        self.assertEqual(self.estimate({"text": "rice"}, secret=TOKEN)[0], 404)
        self.assertIn(f"/{TOKEN}/panel", self.get(f"/{SECRET}/")[2])

    def test_an_empty_database(self):
        _, data = self.panel()
        self.assertEqual((data["day"], data["test"], data["receivedAt"], data["streak"]), ("2026-12-17", False, None, 0))
        self.assertEqual(data["status"], {
            "done": 0, "goal": 5, "doneToday": False, "proof": "none", "mustGoToday": True, "missedYesterday": False,
            "vacation": False, "planned": False, "penalty": [], "reviewDue": False, "reported": False, "daysLeft": 4})
        self.assertEqual([d["state"] for d in data["week"]],
                         ["rest", "rest", "rest", "rest", "later", "later", "rest"])
        self.assertEqual(data["training"], {"plan": None, "last": None})
        self.assertEqual(data["food"], {"kcal": 0, "kcalGoal": None, "protein": 0, "proteinGoal": None,
                                        "bottles": 0, "bottleGoal": 2, "receivedAt": None})
        self.assertEqual(data["sleep"], {"nights": [], "score": None, "receivedAt": None})

    def test_a_full_day_and_nothing_private(self):
        self.now = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)  # Friday, a training day
        press = [{"reps": 8, "weightKg": 100, "type": "warmup"}, {"reps": 8, "weightKg": 50}, {"reps": 6, "weightKg": 60}]
        self.store("workout-a.json", workout("Upper", "2026-12-08", [("Press", [{"reps": 5, "weightKg": 90}])]))
        self.store("workout-b.json", workout("Upper", "2026-12-15", [("Press", press), ("Dip", [{"reps": 9}])]))
        exercises = [{"name": "Press", "sets": [{"type": "warmup"}, {}, {"type": "failure"}]},
                     {"name": "Dip", "sets": [{}]}, {"name": "Curl", "sets": []}]
        self.store("payload.json", {"plans": [plan("Lower", weekdays=[1]), plan("Upper", exercises, [5])]})
        self.store("food-log.json", {"goal": {"daily": {"kcal": 2300, "protein": 150}},
                                     "entries": [meal("2026-12-18", "12:00", 300)], "water": [{"at": at("2026-12-18")}]})
        self.store("sleep.json", [night(f"2026-12-{d:02}", 6.66, d) for d in (18, 10, 11, 12, 13, 14, 15, 16, 17)])
        self.put_day("2026-12-16", 1)
        self.put_day("2026-12-17", 2, triggers="SECRETTRIGGER")
        self.put_day("2026-12-18", 0, emergencies=[{"reason": "SECRETEMERGENCY", "approved": False, "at": at("2026-12-18")}])
        self.store("coach.json", [{"role": "user", "text": "SECRETCHAT", "at": at("2026-12-18")}])
        self.store("place-1.json", {"kind": "home", "at": at("2026-12-18"), "day": "2026-12-19", "cancel": False,
                                    "place": {"latitude": -12.345678, "longitude": -45.6789, "name": "SECRETPLACE"}})
        self.store("profile.json", {"oath": "SECRETOATH", "weightKg": 123.45})
        body, data = self.panel()
        for private in ("SECRET", "12.345", "45.67", "123.45"):
            self.assertNotIn(private, body)
        self.assertEqual(data["receivedAt"], "2026-12-18T15:00:00+00:00")
        self.assertEqual(data["training"], {
            "plan": {"name": "Upper", "exercises": [{"name": "Press", "sets": 2, "lastKg": 60},
                                                    {"name": "Dip", "sets": 1, "lastKg": None},
                                                    {"name": "Curl", "sets": 0, "lastKg": None}]},
            "last": {"title": "Upper", "day": "2026-12-15"}})
        self.assertEqual(data["food"], {"kcal": 600, "kcalGoal": 2300, "protein": 30, "proteinGoal": 150, "bottles": 1,
                                        "bottleGoal": 2, "receivedAt": "2026-12-18T15:00:00+00:00"})
        self.assertEqual([n["day"] for n in data["sleep"]["nights"]], [f"2026-12-{d}" for d in range(12, 19)])
        self.assertEqual((data["sleep"]["nights"][0]["hours"], data["sleep"]["score"]), (6.7, 18))
        self.assertEqual([d["state"] for d in data["week"]],
                         ["rest", "rest", "done", "done", "today", "later", "rest"])
        # The two proof days and the workout of the 15th, a planned day; today is open.
        self.assertEqual(data["streak"], 3)
        self.assertEqual((data["status"]["done"], data["status"]["daysLeft"], data["status"]["planned"]), (2, 3, True))

    def test_the_rotation_when_no_routine_has_the_weekday(self):
        self.now = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)
        self.store("payload.json", {"plans": [plan("A", weekdays=[1]), plan("Loose"), plan("B", weekdays=[2])]})
        self.assertEqual(self.panel()[1]["training"]["plan"]["name"], "A")
        self.store("w1.json", workout("A", "2026-12-14"))
        self.store("w2.json", workout("B", "2026-12-08"))
        self.store("w3.json", workout("Loose", "2026-11-20"))  # not part of the week
        self.assertEqual(self.panel()[1]["training"]["plan"]["name"], "B")

    def test_the_day_turns_in_the_server_zone(self):
        self.now = datetime(2026, 12, 18, 2, 30, tzinfo=timezone.utc)  # still Thursday 23:30 in São Paulo
        self.store("food-log.json", {"entries": [meal("2026-12-17", "02:59", 100), meal("2026-12-18", "02:00", 200)],
                                     "water": [{"at": at("2026-12-17", "03:00")}, {"at": at("2026-12-18", "03:00")}]})
        self.store("w.json", workout("Late", "2026-12-18", time="01:00"))
        _, data = self.panel()
        self.assertEqual(data["day"], "2026-12-17")
        self.assertEqual((data["food"]["kcal"], data["food"]["bottles"]), (400, 1))
        self.assertEqual(data["training"]["last"], {"title": "Late", "day": "2026-12-17"})
        self.assertEqual(data["streak"], 1)

    def test_week_states_review_and_vacation(self):
        self.put_day("2026-12-14", 1)
        self.put_day("2026-12-17", 0, triggers="work")
        _, data = self.panel()
        self.assertEqual([d["state"] for d in data["week"]],
                         ["done", "missed", "missed", "rest", "later", "later", "rest"])
        self.assertTrue(data["status"]["reported"])
        self.assertTrue(data["status"]["reviewDue"])
        self.assertEqual(data["streak"], 0)
        self.now = datetime(2026, 12, 31, 15, 0, tzinfo=timezone.utc)
        _, data = self.panel()
        self.assertEqual([d["state"] for d in data["week"]], ["missed"] + ["vacation"] * 6)
        self.assertEqual((data["status"]["vacation"], data["status"]["daysLeft"], data["training"]["plan"]), (True, 0, None))

    def test_cardio_at_home_does_not_pay_a_penalty_day(self):
        self.now = datetime(2027, 1, 14, 15, 0, tzinfo=timezone.utc)  # Thursday, after the test period
        self.put_day("2027-01-11", 0)
        self.put_day("2027-01-12", 0)
        self.put_day("2027-01-13", 4)  # a penalty day: two misses in a row
        _, data = self.panel()
        self.assertEqual(data["streak"], 0)
        self.assertEqual([d["state"] for d in data["week"]][:3], ["missed"] * 3)
        for proof, streak, state in ((2, 1, "done"), (3, 1, "done"), (1, 0, "missed")):
            self.put_day("2027-01-13", proof)
            _, data = self.panel()
            self.assertEqual((data["streak"], data["week"][2]["state"]), (streak, state), proof)

    def test_odd_files_never_break_it(self):
        self.now = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)
        for body in ({"plans": "no"}, {"plans": [1, {"name": 2}, {"name": "A", "exercises": "x", "weekdays": 5}]}):
            self.store("payload.json", body)
            self.panel()
        self.store("w.json", {"exercises": ["not an object"], "startedAt": "soon"})
        self.store("sleep.json", ["x", {"night": {"day": 3}}])
        self.store("food-log.json", {"entries": [], "goal": {"daily": {"kcal": float("nan"), "protein": "much"}}})
        body, data = self.panel()
        self.assertNotIn("NaN", body)
        self.assertEqual((data["food"]["kcalGoal"], data["food"]["proteinGoal"], data["sleep"]["nights"]), (None, None, []))

if __name__ == "__main__":
    unittest.main()
