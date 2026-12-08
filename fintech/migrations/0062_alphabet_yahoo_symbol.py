from django.db import migrations

# Alphabet A: Yahoos ISIN-Suche liefert für US02079K3059 nichts, der Kurs hing
# damit allein an Comdirect und stand monatelang still (Winners & Losers zeigte
# am 08.12.2026 −20,53 % „Tagesverlust“ gegen einen Kurs vom Mai 2026).
ISIN = "US02079K3059"
YAHOO_SYMBOL = "GOOGL"  # verifiziert gegen query1.finance.yahoo.com/v8/finance/chart/GOOGL (USD → EUR)


def forwards(apps, schema_editor):
    Asset = apps.get_model("fintech", "Asset")
    FiftyTwoWeekRange = apps.get_model("fintech", "FiftyTwoWeekRange")
    updated = Asset.objects.filter(isin=ISIN).update(
        yahoo_symbol=YAHOO_SYMBOL, price_fetch_blocked=False, price_fetch_failing_since=None,
    )
    # 52W-Werte kamen über Comdirect in USD, wurden aber als EUR gespeichert
    # (comdirect_finance nahm immer EUR an) — löschen, werden neu geladen.
    deleted, _ = FiftyTwoWeekRange.objects.filter(asset_id=ISIN, skip_yahoo=False).delete()
    if updated:
        print(f"[yahoo-symbol-migration] {ISIN} → yahoo_symbol='{YAHOO_SYMBOL}', entsperrt, "
              f"{deleted} 52W-Eintrag/-Einträge gelöscht.")
    else:
        print(f"[yahoo-symbol-migration] Asset {ISIN} nicht gefunden — übersprungen.")


def backwards(apps, schema_editor):
    Asset = apps.get_model("fintech", "Asset")
    Asset.objects.filter(isin=ISIN, yahoo_symbol=YAHOO_SYMBOL).update(yahoo_symbol=None)


class Migration(migrations.Migration):

    dependencies = [
        ("fintech", "0061_asset_price_attempted_at"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
