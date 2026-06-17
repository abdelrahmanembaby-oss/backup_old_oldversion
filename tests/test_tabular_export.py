import pandas as pd

from app.constants.formats import FORMAT_REGISTRY, serialize_export_formats
from app.services.gis.tabular.export import export_tabular_to_format


def test_tabular_export_formats_are_tabular_only():
    formats = {item["id"]: item for item in serialize_export_formats()}

    assert formats["csv"]["kinds"] == ["tabular"]
    assert formats["parquet"]["kinds"] == ["tabular"]
    assert FORMAT_REGISTRY["csv"].supports_kind("tabular") is True
    assert FORMAT_REGISTRY["csv"].supports_kind("vector") is False
    assert FORMAT_REGISTRY["parquet"].supports_kind("tabular") is True
    assert FORMAT_REGISTRY["parquet"].supports_kind("vector") is False


def test_export_tabular_parquet_to_csv(tmp_path):
    source = tmp_path / "table.parquet"
    output = tmp_path / "table.csv"
    pd.DataFrame({"name": ["a", "b"], "value": [1, 2]}).to_parquet(source, index=False)

    result = export_tabular_to_format(
        source_path=source,
        output_path=output,
        format_config=FORMAT_REGISTRY["csv"],
    )

    assert result == [output]
    assert output.read_text(encoding="utf-8").splitlines() == [
        "name,value",
        "a,1",
        "b,2",
    ]


def test_export_tabular_csv_to_parquet(tmp_path):
    source = tmp_path / "table.csv"
    output = tmp_path / "table.parquet"
    source.write_text("name,value\na,1\nb,2\n", encoding="utf-8")

    result = export_tabular_to_format(
        source_path=source,
        output_path=output,
        format_config=FORMAT_REGISTRY["parquet"],
    )

    assert result == [output]
    exported = pd.read_parquet(output)
    assert exported.to_dict(orient="records") == [
        {"name": "a", "value": 1},
        {"name": "b", "value": 2},
    ]
