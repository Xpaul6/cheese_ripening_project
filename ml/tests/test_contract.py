from pathlib import Path

import yaml
from jsonschema import Draft202012Validator


def test_prediction_matches_shared_contract(client):
    contract = yaml.safe_load(
        (Path(__file__).resolve().parents[2] / "docs/api/openapi.yaml").read_text(encoding="utf-8")
    )
    schema = contract["components"]["schemas"]["Prediction"]
    Draft202012Validator.check_schema(schema)
    response = client.post("/predict", json={"batch_ids": [1, 2, 3]})
    assert response.status_code == 200
    validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
    for prediction in response.json()["predictions"]:
        validator.validate(prediction)
    assert contract["paths"]["/predict"]["servers"] == [{"url": "http://localhost:8001"}]


def test_demo_prediction_matches_shared_contract(client):
    contract = yaml.safe_load(
        (Path(__file__).resolve().parents[2] / "docs/api/openapi.yaml").read_text(encoding="utf-8")
    )
    schema = {"$ref": "#/components/schemas/DemoPrediction", "components": contract["components"]}
    validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
    response = client.post("/demo/predict", json={"batch_ids": [1]})
    assert response.status_code == 200
    validator.validate(response.json()["predictions"][0])
