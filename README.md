# OpenBooks

OpenBooks is a local, single-user expense tracker. Record a payment in US dollars, assign it to a category and see where your money went each month.

## Run it

Use a recent browser and Python 3.10 or later with SQLite. All runtime dependencies come with a standard Python installation. No cloud account, connection to QuickBooks or package installation is required.

From the OpenBooks directory, start the demo with fictional payments.

```sh
python3 openbooks.py --demo --port 8766
```

Visit [the demo](http://127.0.0.1:8766). The **Sample data** label identifies the demo database. Your changes stay there between runs.

To start with your own empty database, run the following in a second terminal or stop the demo with Ctrl+C first.

```sh
python3 openbooks.py
```

Open [your local expense list](http://127.0.0.1:8765). Keep the terminal running while you use OpenBooks. Ctrl+C stops the server.

## Record a payment

1. Select **Add expense**. Enter the payee, amount and date you paid. The date defaults to today in the current month and the first day of any other selected month.
2. Choose a category and optionally add a description. Check the amount and date before selecting **Save expense**.
3. OpenBooks shows the month of the payment. Use the arrows, month picker or bars to switch months. The ring shows how much each category contributed to the selected total.
4. To change a category, select its label in the transaction list. The category totals update immediately.

Only the category can be changed after saving. There is no delete action in this version. Each record represents one paid expense in one of 12 categories. Amounts must be positive and have at most two decimal places. OpenBooks stores whole cents and groups dates by calendar month.

## Local data

| Mode | SQLite file |
| --- | --- |
| Personal | `~/.local/share/openbooks/expenses.sqlite3` |
| Demo | `~/.local/share/openbooks/demo.sqlite3` |

Set `OPENBOOKS_DATA_DIR` to choose a different storage directory. Stop the server before copying the database for a backup. The demo initializes once with the current month and five previous months.

This app binds to the loopback address. It has no user authentication or application-level database encryption. Use it on a trusted computer and keep the server private. It does not import, sync or change anything in QuickBooks.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

The tests use temporary SQLite files and a local HTTP server on a dynamically selected port.

## License

[MIT](LICENSE.md)
