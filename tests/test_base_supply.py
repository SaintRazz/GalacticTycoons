import unittest
from unittest.mock import patch

from api_client import (
    ApiClientError,
    _build_base_supply_summary,
    get_base_supply_summary,
)
from app import app


class BaseSupplySummaryTests(unittest.TestCase):
    def setUp(self):
        self.game_data = {
            "materials": [
                {"id": 10, "name": "Ale"},
                {"id": 12, "name": "Rations"},
                {"id": 16, "name": "Drinking Water"},
                {"id": 17, "name": "Tools"},
                {"id": 44, "name": "Workwear"},
                {"id": 130, "name": "Pie"},
            ],
            "recipes": [
                {
                    "id": 1,
                    "producedIn": 7,
                    "timeMinutes": 60,
                    "output": {"id": 12, "a": 2},
                    "inputs": [{"id": 16, "a": 1}],
                },
            ],
            "buildings": [
                {
                    "id": 7,
                    "specialization": 8,
                    "workersNeeded": [10, 0, 0, 0],
                },
            ],
            "workers": [
                {
                    "type": 1,
                    "consumables": [
                        {"matId": 12, "essential": True},
                        {"matId": 16, "essential": True},
                        {"matId": 17, "essential": True},
                    ],
                },
            ],
            "galaxyConfig": {
                "prodBonusPerTech": 5,
            },
        }
        self.company = {
            "technologies": [
                {"id": 8, "level": 2},
            ],
        }
        self.bases = [
            {
                "id": 101,
                "name": "North",
                "workforce": {
                    "workersCount": [10, 0, 0, 0],
                    "workersNeeded": [10, 0, 0, 0],
                    "workersSatisfaction": [1, 0, 0, 0],
                    "consumptionMaterials": [
                        {"matId": 12, "rate": 2, "isEating": True},
                        {"matId": 16, "rate": 3, "isEating": True},
                        {"matId": 17, "rate": 1, "isEating": True},
                    ],
                },
                "buildingSlots": [
                    {
                        "building": {
                            "type": 7,
                            "level": 2,
                            "cond": 0.8,
                        },
                    },
                ],
                "productionOrders": [
                    {"rId": 1},
                ],
            },
            {
                "id": 102,
                "name": "South",
                "workforce": {
                    "workersCount": [0, 0, 0, 0],
                    "workersNeeded": [0, 0, 0, 0],
                    "workersSatisfaction": [0, 0, 0, 0],
                    "consumptionMaterials": [
                        {"matId": 12, "rate": 0.5, "isEating": True},
                    ],
                },
                "buildingSlots": [],
                "productionOrders": [],
            },
        ]

    def test_company_and_base_rates_include_production_and_worker_use(self):
        result = _build_base_supply_summary(
            self.bases,
            self.company,
            self.game_data,
        )

        rations = next(
            item
            for item in result["materials"]
            if item["id"] == 12
        )
        water = next(
            item
            for item in result["materials"]
            if item["id"] == 16
        )
        north = result["bases"][0]
        north_rations = next(
            item
            for item in north["materials"]
            if item["id"] == 12
        )

        self.assertAlmostEqual(rations["production"], 105.6)
        self.assertAlmostEqual(rations["workforce_consumption"], 2.5)
        self.assertAlmostEqual(rations["net"], 103.1)
        self.assertAlmostEqual(water["production_consumption"], 52.8)
        self.assertAlmostEqual(water["workforce_consumption"], 3)
        self.assertAlmostEqual(water["net"], -55.8)
        self.assertAlmostEqual(north_rations["net"], 103.6)
        self.assertEqual(len(result["materials"]), 6)
        self.assertEqual(
            [base["name"] for base in result["bases"]],
            ["North", "South"],
        )

    def test_base_supply_route_requires_a_json_object_and_api_key(self):
        client = app.test_client()

        invalid_body = client.post(
            "/api/base-supply",
            json=["not", "an", "object"],
        )
        missing_key = client.post(
            "/api/base-supply",
            json={},
        )

        self.assertEqual(invalid_body.status_code, 400)
        self.assertEqual(missing_key.status_code, 400)

    def test_base_supply_tab_is_available_on_the_home_page(self):
        response = app.test_client().get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b'id="base-tab"', response.data)
        self.assertIn(b'id="base-form"', response.data)
        self.assertIn(b'Limited-access Company API Key', response.data)

    @patch("app.get_base_supply_summary")
    def test_base_supply_route_returns_completed_summary(self, get_summary):
        get_summary.return_value = {
            "materials": [],
            "bases": [],
        }

        response = app.test_client().post(
            "/api/base-supply",
            json={"api_key": "temporary-test-key"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json(),
            {
                "status": "complete",
                "summary": {
                    "materials": [],
                    "bases": [],
                },
            },
        )
        get_summary.assert_called_once_with("temporary-test-key")

    @patch("api_client._get_json")
    def test_summary_fetches_limited_access_company_data(self, get_json):
        get_json.side_effect = [
            self.bases,
            self.company,
            self.game_data,
        ]

        result = get_base_supply_summary("temporary-test-key")

        self.assertEqual(len(result["bases"]), 2)
        self.assertEqual(
            [call.args[0] for call in get_json.call_args_list],
            [
                "https://api.g2.galactictycoons.com/public/company/bases",
                "https://api.g2.galactictycoons.com/public/company",
                "https://api.g2.galactictycoons.com/gamedata.json",
            ],
        )
        self.assertTrue(
            all(
                call.args[1] == "temporary-test-key"
                for call in get_json.call_args_list
            )
        )

    def test_missing_workforce_values_raise_an_api_error(self):
        self.bases[0]["workforce"]["workersCount"] = []

        with self.assertRaisesRegex(
            ApiClientError,
            "incomplete workforce data",
        ):
            _build_base_supply_summary(
                self.bases,
                self.company,
                self.game_data,
            )

    def test_empty_building_slots_are_ignored(self):
        self.bases[0]["buildingSlots"].insert(0, None)

        result = _build_base_supply_summary(
            self.bases,
            self.company,
            self.game_data,
        )

        rations = next(
            item
            for item in result["materials"]
            if item["id"] == 12
        )
        self.assertAlmostEqual(rations["production"], 105.6)

    def test_invalid_building_slot_reports_received_value_type(self):
        self.bases[0]["buildingSlots"].insert(0, "unexpected")

        with self.assertRaisesRegex(
            ApiClientError,
            "building slot as str; expected an object",
        ):
            _build_base_supply_summary(
                self.bases,
                self.company,
                self.game_data,
            )

    def test_building_condition_above_one_is_capped_for_production(self):
        self.bases[0]["buildingSlots"][0]["building"]["cond"] = 1.0793419

        result = _build_base_supply_summary(
            self.bases,
            self.company,
            self.game_data,
        )

        rations = next(
            item
            for item in result["materials"]
            if item["id"] == 12
        )
        self.assertAlmostEqual(rations["production"], 105.6)

    def test_negative_building_condition_identifies_the_field(self):
        self.bases[0]["buildingSlots"][0]["building"]["cond"] = -0.1

        with self.assertRaisesRegex(
            ApiClientError,
            "invalid building field\\(s\\): cond=-0\\.1 \\(expected >=0\\)",
        ):
            _build_base_supply_summary(
                self.bases,
                self.company,
                self.game_data,
            )

    def test_missing_essential_supply_reduces_the_research_bonus(self):
        self.bases[0]["workforce"]["consumptionMaterials"][1][
            "isEating"
        ] = False

        result = _build_base_supply_summary(
            self.bases,
            self.company,
            self.game_data,
        )
        rations = next(
            item
            for item in result["materials"]
            if item["id"] == 12
        )

        self.assertAlmostEqual(rations["production"], 102.4)


if __name__ == "__main__":
    unittest.main()
