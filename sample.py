"""Fictional entries for the separate demo database only."""

from datetime import date


def sample_expenses(today):
    this_month = today.year * 12 + today.month - 1
    for offset, office, travel, meals, software in (
        (5, 34000, 84000, 28105, 25400),
        (4, 53000, 141483, 45325, 40400),
        (3, 10890, 24600, 15700, 25400),
        (2, 63491, 177000, 38537, 68000),
        (1, 38200, 56400, 35042, 55400),
    ):
        year, month = divmod(this_month - offset, 12)
        for day, payee, category, description, cents in (
            (1, "Atlas Studios", "Rent", "Studio rent", 165000),
            (5, "Linear", "Software", "Team subscription", software),
            (12, "Paper & Co.", "Office supplies", "Studio materials", office),
            (14, "Amtrak", "Travel", "Client visits", travel),
            (19, "Olive Kitchen", "Meals", "Team lunch", meals),
        ):
            yield date(year, month + 1, day).isoformat(), payee, category, description, cents

    for day, payee, category, description, cents in (
        (24, "Figma", "Software", "Professional plan", 4500),
        (23, "Blue Bottle Coffee", "Meals", "Client meeting", 2875),
        (22, "Delta Air Lines", "Travel", "Flight to San Francisco", 48620),
        (21, "Staples", "Office supplies", "Printer ink and paper", 12450),
        (19, "Adobe", "Software", "Creative Cloud", 6599),
        (16, "Olive Kitchen", "Meals", "Team dinner", 18640),
        (13, "Metro Fiber", "Utilities", "Studio internet", 9900),
        (11, "Paper & Co.", "Office supplies", "Packaging materials", 24380),
        (9, "Northline Hotel", "Travel", "Conference accommodation", 54000),
        (7, "GitHub", "Software", "Annual team plan", 48000),
        (5, "City Electric", "Utilities", "Electricity", 16350),
        (1, "Atlas Studios", "Rent", "Studio rent", 165000),
    ):
        yield today.replace(day=min(day, today.day)).isoformat(), payee, category, description, cents


def sample_bank_files(today):
    day = today.isoformat()
    figma = today.replace(day=min(24, today.day)).isoformat()
    return {
        "Checking": ("date,description,amount,id\n"
                     f"{figma},FIGMA DESIGN PLAN,-45.00,check-1\n"
                     f"{day},Transfer to savings,-500.00,check-2\n"
                     f"{day},Oak Street Cafe,-18.75,check-3\n"),
        "Savings": f"date,description,amount,id\n{day},Transfer from checking,500.00,save-1\n",
    }


def sample_workflows(db, today):
    import billing
    import receipts

    receipts.add(db, {"vendor": "Figma", "amount": "45.00",
                      "paid_on": today.replace(day=min(24, today.day)).isoformat()})
    receipts.save_rule(db, {"account": "Checking", "memo": "Oak Street Cafe", "category": "Meals"})
    billing.save_time(db, {"customer": "Willow Studio", "worked_on": today.isoformat(), "minutes": 120,
                           "rate": "60.00", "description": "Layout review"})
