from chat_orchestrator.profiles import (
    find_file,
    profile_databases,
    profile_files,
    summarize_profile,
)

from .conftest import DAILY_FILE, STATIONS_FILE, WEATHER, field, file_object, weather_profile

DATABASE = "db-mathe"


def database_profile(table_url: str = "ds_mathe.public.answers") -> dict:
    return {
        "name": "MathE",
        "distribution": [
            {
                "@type": "dg:DatabaseConnection",
                "@id": DATABASE,
                "contentUrl": "postgresql://db.example:5432/ds_mathe",
            },
            file_object(
                "table-answers",
                "answers",
                table_url,
                encoding="text/sql",
                containedIn={"@id": DATABASE},
            ),
            file_object("doc", "guide.pdf", "s3://dataset/x/guide.pdf", "application/pdf"),
        ],
        "recordSet": [
            {"name": "answers", "field": [field("score", "table-answers", "sc:Integer")]},
            {"name": "guide.pdf", "summary": "How to use the data.", "keywords": ["maths"]},
        ],
    }


def test_files_get_their_columns_and_statistics():
    files = {f.file_id: f for f in profile_files(weather_profile())}

    stations, daily = files[STATIONS_FILE], files[DAILY_FILE]
    assert stations.table_format == "csv"
    assert [c.name for c in stations.columns] == ["station_id", "city"]
    assert stations.columns[1].unique_count == 2
    assert stations.row_count == 3
    t_max = daily.columns[2]
    assert (t_max.data_type, t_max.minimum, t_max.maximum) == ("Float", 29.0, 36.5)


def test_samples_are_deduplicated_shortened_and_limited():
    profile = weather_profile()
    profile["recordSet"][0]["field"][1]["sample"] = ["ATHENS", "ATHENS", None, "x" * 60, "A", "B"]

    city = profile_files(profile)[0].columns[1]

    assert city.samples == ["ATHENS", "x" * 40 + "…", "A", "B"]


def test_which_files_are_tables():
    profile = {
        "distribution": [
            file_object("json-flat", "a.json", "s3://d/a.json", "application/json"),
            file_object("json-cols", "b.json", "s3://d/b.json", "application/json"),
            file_object("parquet", "c.parquet", "s3://d/c.parquet", encoding=""),
            file_object("pdf", "d.pdf", "s3://d/d.pdf", "application/pdf"),
        ],
        "recordSet": [{"name": "b", "field": [field("x", "json-cols")]}],
    }

    formats = {f.file_id: f.table_format for f in profile_files(profile)}

    # JSON is a table only when the profiler found columns in it
    assert formats == {"json-flat": None, "json-cols": "json", "parquet": "parquet", "pdf": None}


def test_database_tables_and_their_location():
    files = {f.file_id: f for f in profile_files(database_profile())}
    table = files["table-answers"]

    assert table.is_database_table and table.table_format == "database"
    assert table.schema_and_table == ("public", "answers")
    assert table.location == "public.answers"
    assert files["doc"].summary == "How to use the data."
    assert files["doc"].keywords == ["maths"]

    databases = profile_databases(database_profile())
    assert databases[DATABASE].name == "ds_mathe"  # from the address, as it has no name
    assert databases[DATABASE].url == "postgresql://db.example:5432/ds_mathe"


def test_database_table_without_a_location_is_in_public():
    profile = database_profile(table_url="")
    profile["distribution"][1].pop("contentUrl")

    table = find_file(profile, "table-answers")

    assert table.schema_and_table == ("public", "answers")


def test_find_file_by_id_then_by_name():
    profile = weather_profile()

    assert find_file(profile, DAILY_FILE).name == "daily.csv"
    assert find_file(profile, "stations.csv").file_id == STATIONS_FILE
    assert find_file(profile, "nothing.csv") is None


def test_summary_shows_tables_and_columns():
    summary = summarize_profile(WEATHER, weather_profile())

    assert summary.startswith("## Dataset: Weather stations\ndataset_id: " + WEATHER)
    assert "Description: Daily maximum temperatures" in summary
    assert f"- table id {STATIONS_FILE}: file stations.csv, text/csv, 3 rows, columns:" in summary
    assert '"city" (Text; 2 distinct)' in summary
    assert '"t_max" (Float; min 29, max 36.5)' in summary
    assert "Passages" not in summary


def test_summary_of_a_database_and_other_files():
    summary = summarize_profile("x", database_profile())

    assert "Database ds_mathe: 1 tables" in summary
    assert "table public.answers of database ds_mathe" in summary
    assert "Other files (text; searched and read with text_qa): 1 × application/pdf" in summary


def test_summary_without_tables_points_to_text_qa():
    profile = {"name": "Texts", "distribution": [file_object("d", "a.pdf", "s3://a.pdf", "x")]}

    assert "No tables: its text is searched and read with text_qa." in summarize_profile(
        "x", profile
    )


def test_files_with_the_same_columns_are_described_once():
    profile = {
        "distribution": [
            file_object("f1", "athens.csv", "s3://d/athens.csv"),
            file_object("f2", "patras.csv", "s3://d/patras.csv"),
        ],
        "recordSet": [
            {"name": "athens.csv", "field": [field("price", "f1")]},
            {"name": "patras.csv", "field": [field("price", "f2")]},
        ],
    }

    summary = summarize_profile("x", profile)

    assert "- table id f2: file patras.csv, text/csv, same columns as athens.csv" in summary
    assert summary.count('"price"') == 1


def test_long_descriptions_are_shortened():
    profile = {"name": "Long", "description": "word " * 300}

    line = next(x for x in summarize_profile("x", profile).splitlines() if x.startswith("Desc"))

    assert line.endswith("…") and len(line) < 620
