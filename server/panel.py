"""The data of the read-only panel (`/<panel token>/panel`): today, the week, training, food and sleep.

Mirrors Core's DayFacts.todaysPlan and daysLeft and Consistency.swift's streak, the one the Training tab shows.
Nothing private leaves here: no chat, places, emergencies, review text, profile, memory or weight.
Whatever is stored, the answer has the same shape: what is missing or odd counts as nothing."""
import json
import math
import sqlite3
from datetime import date, datetime, timezone

import commitment

BOTTLE_GOAL = 2  # Core's WaterBottle.dailyGoal
NIGHTS = 7


def number(x):
    """`x` when it is a number JSON can carry, else None."""
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else None


def query(db, sql):
    # ponytail: the views fail whole on one file of an odd shape (the app writes none), so that part shows empty.
    try:
        return db.execute(sql).fetchall()
    except sqlite3.Error:
        return []


def stored(db, name):
    """(the file's JSON as an object, or {}; when it arrived, or None)."""
    for info, received in query(db, f"SELECT info, received_at FROM files WHERE name = '{name}'"):
        try:
            info = json.loads(info)
        except (ValueError, RecursionError):
            info = None
        return info if isinstance(info, dict) else {}, received
    return {}, None


def dicts(x):
    return [item for item in x if isinstance(item, dict)] if isinstance(x, list) else []


def local_day(at, zone):
    """The local day of a view's UTC time, or None."""
    try:
        return datetime.fromisoformat(at).replace(tzinfo=timezone.utc).astimezone(zone).date().isoformat()
    except (TypeError, ValueError, OverflowError):
        return None


def todays_plan(plans, today, rules, workouts):
    """DayFacts.todaysPlan. `workouts` are (title, started at, local day)."""
    if not commitment.is_training_day(today, rules):
        return None
    weekday = date.fromisoformat(today).isoweekday()
    for plan in plans:
        if weekday in plan["weekdays"]:
            return plan
    # The rotation: among the routines with a day (all when none has), the one trained longest ago in six weeks.
    since = commitment.add_days(-42, today)
    candidates = [p for p in plans if p["weekdays"]] or plans
    last = []
    for plan in candidates:
        times = [at for title, at, day in workouts if title == plan["name"] and since <= day < today]
        if times:
            last.append((max(times), plan["name"]))
    name = min(last, key=lambda x: x[0])[1] if last else candidates[0]["name"] if candidates else None
    return next((p for p in plans if p["name"] == name), None)


def training(db, today, rules, workouts):
    plans = [{"name": p["name"], "exercises": dicts(p.get("exercises")),
              "weekdays": p["weekdays"] if isinstance(p.get("weekdays"), list) else []}
             for p in dicts(stored(db, "payload.json")[0].get("plans")) if isinstance(p.get("name"), str)]
    plan = todays_plan(plans, today, rules, workouts)
    if plan:
        # {exercise: [its latest workout's (start, file), heaviest weight there]}
        latest = {}
        for name, at, file, kind, weight in query(db, "SELECT exercise, workout_started_at, workout, type, weight_kg FROM sets"):
            key = (at or "", file)
            if name not in latest or key > latest[name][0]:
                latest[name] = [key, None]
            weight = number(weight)
            if key == latest[name][0] and kind != "warmup" and weight is not None:
                latest[name][1] = weight if latest[name][1] is None else max(weight, latest[name][1])
        plan = {"name": plan["name"], "exercises": [
            {"name": e["name"], "sets": sum(1 for s in dicts(e.get("sets")) if s.get("type") != "warmup"),
             "lastKg": latest.get(e["name"], [None, None])[1]}
            for e in plan["exercises"] if isinstance(e.get("name"), str)]}
    title, at, day = max(workouts, key=lambda w: w[1], default=(None, None, None))
    return {"plan": plan, "last": {"title": title, "day": day} if day else None}


def food(db, today, zone):
    log, received = stored(db, "food-log.json")
    goal = log.get("goal")
    daily = goal.get("daily") if isinstance(goal, dict) else None
    daily = daily if isinstance(daily, dict) else {}
    eaten = [(kcal, protein) for at, kcal, protein in query(db, "SELECT at, kcal, protein FROM meals")
             if local_day(at, zone) == today]

    def total(column):
        return round(number(sum(number(row[column]) or 0 for row in eaten)) or 0)

    return {"kcal": total(0), "kcalGoal": number(daily.get("kcal")),
            "protein": total(1), "proteinGoal": number(daily.get("protein")),
            "bottles": sum(1 for at, in query(db, "SELECT at FROM water") if local_day(at, zone) == today),
            "bottleGoal": BOTTLE_GOAL, "receivedAt": received}


def sleep(db):
    nights = []
    for day, hours, score in query(db, "SELECT day, asleep_h, score FROM nights"):
        try:
            date.fromisoformat(day)
        except (TypeError, ValueError):
            continue
        if number(hours) is not None:
            nights.append((day, round(hours, 1), number(score)))
    nights = sorted(nights, key=lambda n: n[0])[-NIGHTS:]
    received = query(db, "SELECT received_at FROM files WHERE name = 'sleep.json'")
    return {"nights": [{"day": day, "hours": hours} for day, hours, _ in nights],
            "score": nights[-1][2] if nights else None, "receivedAt": received[0][0] if received else None}


def streak(today, counted, rules, worked):
    """Days trained in a row, as CommitmentRules.streak(today:proofs:worked:) in Consistency.swift."""
    first = min(set(counted) | worked, default=None)
    total, day = 0, today
    while first and day >= first:
        penalty = commitment.status(day, counted, rules)["penalty"]
        if day in worked or commitment.trained(day, counted, rules):
            total += 1
        elif day < today and (penalty or commitment.is_training_day(day, rules)):
            break  # missed; a rest day or today still open doesn't break it
        day = commitment.add_days(-1, day)
    return total


def week(today, counted, rules, worked):
    states = []
    for day in commitment.week(today):
        # A finished workout pays a penalty day too, as in streak; on its own it still doesn't count here.
        counts = counted.get(day, 0) >= commitment.MINIMUM_PROOF
        if counts and (day in worked or commitment.trained(day, counted, rules)):
            state = "done"
        elif commitment.is_vacation(day, rules):
            state = "vacation"
        elif not commitment.is_training_day(day, rules):
            state = "rest"
        elif day >= today:
            state = "today" if day == today else "later"
        else:
            state = "missed" if counted and day >= min(counted) else "rest"
        states.append({"day": day, "state": state})
    return states


def data(db, today, zone, counted, rules, proof_names):
    """The panel's JSON object. `counted` and `rules` as the rest of the server reads them."""
    workouts = [(title, at, day) for title, at in query(db, "SELECT title, started_at FROM workouts")
                if (day := local_day(at, zone))]
    reviewed = {day for day, in query(db, "SELECT day FROM reviews")}
    state = commitment.status(today, counted, rules)
    left = sum(1 for d in commitment.week(today) if d >= today and not commitment.is_vacation(d, rules))
    worked = {day for _, _, day in workouts}
    received = query(db, "SELECT max(received_at) FROM files")
    return {
        "day": today, "test": today <= commitment.TEST_UNTIL,
        "receivedAt": received[0][0] if received else None,
        "status": {
            "done": state["done"], "goal": state["goal"], "doneToday": state["doneToday"],
            "proof": proof_names[counted.get(today, 0)], "mustGoToday": state["mustGoToday"],
            "missedYesterday": state["missedYesterday"], "vacation": state["isVacation"],
            "planned": state["plannedToday"], "penalty": state["penalty"],
            "reviewDue": commitment.review_due(today, state, commitment.add_days(-1, today) in reviewed),
            "reported": today in reviewed,
            "daysLeft": left - (1 if state["doneToday"] and not state["isVacation"] else 0),
        },
        "streak": streak(today, counted, rules, worked),
        "week": week(today, counted, rules, worked),
        "training": training(db, today, rules, workouts),
        "food": food(db, today, zone),
        "sleep": sleep(db),
    }
