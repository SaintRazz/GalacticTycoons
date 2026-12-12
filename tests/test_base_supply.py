import unittest
from unittest.mock import Mock, patch

from api_client import (
    API_URL,
    ApiClientError,
    _build_base_supply_summary,
    _get_json,
    capture_api_usage,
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
            "ships": [],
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

    def test_stockout_estimates_use_current_warehouse_inventory(self):
        self.bases[0]["warehouse"] = {
            "mats": [
                {"id": 12, "am": 24},
                {"id": 16, "am": 12},
            ],
        }
        self.bases[1]["warehouse"] = {
            "mats": [
                {"id": 12, "am": 6},
            ],
        }

        result = _build_base_supply_summary(
            self.bases,
            self.company,
            self.game_data,
        )

        company_water = next(
            item
            for item in result["materials"]
            if item["id"] == 16
        )
        company_rations = next(
            item
            for item in result["materials"]
            if item["id"] == 12
        )
        south_rations = next(
            item
            for item in result["bases"][1]["materials"]
            if item["id"] == 12
        )
        north_rations = next(
            item
            for item in result["bases"][0]["materials"]
            if item["id"] == 12
        )

        self.assertAlmostEqual(
            company_water["stockout_days"],
            12 / 55.8,
        )
        self.assertEqual(company_water["stock"], 12)
        self.assertAlmostEqual(
            company_water["four_day_stock_target"],
            223.2,
        )
        self.assertAlmostEqual(
            company_water["additional_stock_needed"],
            211.2,
        )
        self.assertEqual(company_rations["stock"], 30)
        self.assertAlmostEqual(
            company_rations["four_day_stock_target"],
            10,
        )
        self.assertEqual(company_rations["additional_stock_needed"], 0)
        self.assertAlmostEqual(south_rations["stockout_days"], 12)
        self.assertIsNone(north_rations["stockout_days"])

    def test_stockout_estimate_is_unavailable_without_warehouse_data(self):
        result = _build_base_supply_summary(
            self.bases,
            self.company,
            self.game_data,
        )

        water = next(
            item
            for item in result["bases"][0]["materials"]
            if item["id"] == 16
        )

        self.assertFalse(water["stock_available"])
        self.assertIsNone(water["stockout_days"])
        self.assertIsNone(water["four_day_stock_target"])
        self.assertIsNone(water["additional_stock_needed"])

    def test_stockout_projection_accounts_for_finite_production_queues(self):
        self.bases[0]["productionOrders"][0]["amt"] = 1
        self.bases[0]["warehouse"] = {"mats": []}
        self.bases[1]["warehouse"] = {"mats": []}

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

        self.assertGreater(rations["net"], 0)
        self.assertAlmostEqual(rations["stockout_days"], 0.8)

    def test_inbound_ship_cargo_is_added_to_its_destination_base_inventory(self):
        self.bases[0]["planetId"] = 1001
        self.bases[0]["warehouse"] = {
            "mats": [{"id": 16, "am": 12}],
        }
        self.bases[1]["planetId"] = 1002
        self.bases[1]["warehouse"] = {"mats": []}
        self.company["ships"] = [
            {
                "name": "Courier",
                "warehouseId": 501,
                "flight": {"destPId": 1001, "type": 1},
            },
            {
                "warehouseId": 502,
                "flight": {"destPId": 1002, "type": 2},
            },
            {
                "warehouseId": 503,
                "flight": {"destPId": 9999, "type": 1},
            },
            {
                "warehouseId": 504,
                "flight": None,
            },
        ]
        ship_warehouses = [
            {
                "id": 501,
                "type": 2,
                "mats": [{"id": 16, "am": 20}],
            },
            {
                "id": 502,
                "type": 2,
                "mats": [{"id": 16, "am": 7}],
            },
            {
                "id": 503,
                "type": 2,
                "mats": [{"id": 16, "am": 99}],
            },
        ]

        result = _build_base_supply_summary(
            self.bases,
            self.company,
            self.game_data,
            ship_warehouses,
        )

        north_water = next(
            item
            for item in result["bases"][0]["materials"]
            if item["id"] == 16
        )
        south_water = next(
            item
            for item in result["bases"][1]["materials"]
            if item["id"] == 16
        )
        company_water = next(
            item
            for item in result["materials"]
            if item["id"] == 16
        )

        self.assertEqual(north_water["stock"], 32)
        self.assertEqual(north_water["in_transit_stock"], 20)
        self.assertEqual(south_water["stock"], 7)
        self.assertEqual(south_water["in_transit_stock"], 7)
        self.assertEqual(company_water["stock"], 39)
        self.assertEqual(company_water["in_transit_stock"], 27)
        self.assertEqual(
            result["deliveries"][0],
            {
                "name": "Courier",
                "manifest": [
                    {"name": "Drinking Water", "quantity": 20},
                ],
                "destination": "North",
            },
        )

    def test_production_display_omits_maintenance_feedstock_and_intermediates(self):
        self.game_data["materials"].extend([
            {"id": 1, "name": "Iron Ore"},
            {"id": 2, "name": "Iron Bar"},
            {"id": 35, "name": "Steel"},
        ])
        self.game_data["recipes"].append({
            "id": 2,
            "producedIn": 7,
            "timeMinutes": 60,
            "output": {"id": 130, "a": 1},
            "inputs": [{"id": 12, "a": 1}],
        })
        self.game_data["recipes"].extend([
            {
                "id": 3,
                "producedIn": 7,
                "timeMinutes": 60,
                "output": {"id": 2, "a": 1},
                "inputs": [{"id": 1, "a": 1}],
            },
            {
                "id": 4,
                "producedIn": 7,
                "timeMinutes": 60,
                "output": {"id": 35, "a": 1},
                "inputs": [{"id": 2, "a": 1}],
            },
        ])
        self.bases[0]["productionOrders"].extend([
            {"rId": 2},
            {"rId": 3},
            {"rId": 4},
        ])
        self.bases[0]["planetId"] = 1001
        self.bases[0]["warehouse"] = {
            "mats": [
                {"id": 10, "am": 50},
                {"id": 1, "am": 13},
            ],
        }
        self.bases[1]["warehouse"] = {"mats": []}
        self.company["ships"] = [
            {
                "name": "Courier",
                "warehouseId": 501,
                "flight": {"destPId": 1001, "type": 1},
            },
        ]
        ship_warehouses = [
            {
                "id": 501,
                "type": 2,
                "mats": [{"id": 1, "am": 13}],
            },
        ]

        result = _build_base_supply_summary(
            self.bases,
            self.company,
            self.game_data,
            ship_warehouses,
        )

        north_production = result["bases"][0]["production"]
        company_production = result["production"]

        self.assertEqual(
            [item["name"] for item in north_production["feedstock"]],
            ["Iron Ore"],
        )
        self.assertEqual(
            [item["name"] for item in north_production["outputs"]],
            ["Pie", "Steel"],
        )
        iron_bar_rates = next(
            item
            for item in north_production["materials"]
            if item["name"] == "Iron Bar"
        )
        self.assertAlmostEqual(iron_bar_rates["production"], 13.2)
        self.assertAlmostEqual(iron_bar_rates["consumption"], 13.2)
        self.assertAlmostEqual(iron_bar_rates["net"], 0)
        self.assertEqual(
            north_production["feedstock"],
            company_production["feedstock"],
        )
        self.assertEqual(
            north_production["outputs"],
            company_production["outputs"],
        )
        self.assertAlmostEqual(
            north_production["feedstock"][0]["rate"],
            13.2,
        )
        output_rates = {
            item["name"]: item["rate"]
            for item in north_production["outputs"]
        }
        self.assertAlmostEqual(output_rates["Pie"], 13.2)
        self.assertAlmostEqual(output_rates["Steel"], 13.2)
        self.assertEqual(north_production["feedstock"][0]["stock"], 26)
        self.assertEqual(
            north_production["feedstock"][0]["in_transit_stock"],
            13,
        )
        self.assertEqual(
            north_production["feedstock"][0]["warehouse_stock"],
            13,
        )
        self.assertAlmostEqual(
            north_production["feedstock"][0]["consumption"],
            13.2,
        )
        self.assertAlmostEqual(
            north_production["feedstock"][0]["net"],
            -13.2,
        )
        self.assertAlmostEqual(
            north_production["feedstock"][0]["stockout_days"],
            26 / 13.2,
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

    def test_api_usage_reports_point_cost_and_rate_limit_headers(self):
        response = Mock()
        response.ok = True
        response.headers = {
            "Rate-Remaining": "488",
            "Rate-Reset": "240",
        }
        response.json.return_value = {}

        with patch("api_client.requests.get", return_value=response):
            with capture_api_usage() as usage:
                _get_json(API_URL, "temporary-test-key")
                _get_json(
                    "https://api.g2.galactictycoons.com/public/company",
                    "temporary-test-key",
                )

        self.assertEqual(
            usage.response_payload(),
            {
                "api_usage": {
                    "points_used": 12,
                    "remaining_points": 488,
                    "reset_seconds": 240,
                },
            },
        )

    def test_base_supply_tab_is_default_on_the_home_page(self):
        response = app.test_client().get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            b'id="base-tab"\n                    class="tool-tab active"\n'
            b'                    aria-controls="base-panel"\n'
            b'                    aria-pressed="true"',
            response.data,
        )
        self.assertIn(
            b'id="market-tab"\n                    class="tool-tab"\n'
            b'                    aria-controls="market-panel"\n'
            b'                    aria-pressed="false"',
            response.data,
        )
        self.assertIn(
            b'id="market-panel" class="tool-panel" '
            b'aria-labelledby="market-heading" hidden',
            response.data,
        )
        self.assertIn(
            b'id="base-panel" class="tool-panel" '
            b'aria-labelledby="base-heading">',
            response.data,
        )
        self.assertIn(b'id="base-tab"', response.data)
        self.assertIn(b'id="base-form"', response.data)
        self.assertIn(b'id="deliveries-tab"', response.data)
        self.assertIn(b'id="delivery-orders"', response.data)
        self.assertIn(b'Limited-access Company API Key', response.data)
        self.assertIn(b'id="refresh-price-button"', response.data)
        self.assertIn(b'id="refresh-supply-button"', response.data)
        self.assertIn(b'id="session-key-status"', response.data)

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
                "api_usage": {
                    "points_used": None,
                    "remaining_points": None,
                    "reset_seconds": None,
                },
            },
        )
        get_summary.assert_called_once_with("temporary-test-key")

    @patch("app.get_base_supply_summary")
    def test_delivery_order_uses_highest_stock_with_eight_days_supply(
        self,
        get_summary,
    ):
        get_summary.return_value = {
            "bases": [
                {
                    "id": 101,
                    "name": "North",
                    "materials": [{
                        "id": 16,
                        "name": "Drinking Water",
                        "net": -2,
                        "consumption": 5,
                        "stock": 8,
                        "warehouse_stock": 8,
                        "stock_available": True,
                        "stockout_days": 3,
                    }],
                },
                {
                    "id": 102,
                    "name": "South",
                    "materials": [{
                        "id": 16,
                        "name": "Drinking Water",
                        "net": 4,
                        "consumption": 2,
                        "stock": 110,
                        "warehouse_stock": 30,
                        "stock_available": True,
                    }],
                },
                {
                    "id": 103,
                    "name": "West",
                    "materials": [{
                        "id": 16,
                        "name": "Drinking Water",
                        "net": 3,
                        "consumption": 9,
                        "stock": 92,
                        "warehouse_stock": 72,
                        "stock_available": True,
                    }],
                },
                {
                    "id": 104,
                    "name": "East",
                    "materials": [{
                        "id": 16,
                        "name": "Drinking Water",
                        "net": 5,
                        "consumption": 13,
                        "stock": 100,
                        "warehouse_stock": 100,
                        "stock_available": True,
                    }],
                },
            ],
        }

        response = app.test_client().post(
            "/api/delivery-order",
            json={
                "api_key": "temporary-test-key",
                "base_id": 101,
                "material_id": 16,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json()["order"],
            {
                "destination_base": "North",
                "resource": "Drinking Water",
                "quantity": 12,
                "source_base": "West",
                "source_stock": 72,
            },
        )
        get_summary.assert_called_once_with("temporary-test-key")

    @patch("app.get_base_supply_summary")
    def test_delivery_order_prefers_eight_day_supply_hub(
        self,
        get_summary,
    ):
        get_summary.return_value = {
            "bases": [
                {
                    "id": 101,
                    "name": "North",
                    "materials": [{
                        "id": 16,
                        "name": "Drinking Water",
                        "net": -2,
                        "consumption": 5,
                        "stock": 8,
                        "warehouse_stock": 8,
                        "stock_available": True,
                    }],
                },
                {
                    "id": 102,
                    "name": "South",
                    "materials": [{
                        "id": 16,
                        "name": "Drinking Water",
                        "net": -1,
                        "consumption": 2,
                        "stock": 120,
                        "warehouse_stock": 120,
                        "stock_available": True,
                    }],
                },
                {
                    "id": 103,
                    "name": "West",
                    "materials": [{
                        "id": 16,
                        "name": "Drinking Water",
                        "net": 2,
                        "consumption": 2,
                        "stock": 100,
                        "warehouse_stock": 100,
                        "stock_available": True,
                    }],
                },
            ],
        }

        response = app.test_client().post(
            "/api/delivery-order",
            json={
                "api_key": "temporary-test-key",
                "base_id": 101,
                "material_id": 16,
            },
        )

        self.assertEqual(response.status_code, 200)
        order = response.get_json()["order"]
        self.assertEqual(order["source_base"], "South")
        self.assertEqual(order["source_stock"], 120)

    @patch("app.get_base_supply_summary")
    def test_delivery_order_is_created_when_target_has_over_four_days_stock(
        self,
        get_summary,
    ):
        base_summary = {
            "bases": [
                {
                    "id": 101,
                    "name": "North",
                    "materials": [{
                        "id": 16,
                        "name": "Drinking Water",
                        "net": -1,
                        "consumption": 5,
                        "stock": 30,
                        "warehouse_stock": 30,
                        "stock_available": True,
                        "stockout_days": 30,
                    }],
                },
                {
                    "id": 102,
                    "name": "South",
                    "materials": [{
                        "id": 16,
                        "name": "Drinking Water",
                        "net": 1,
                        "consumption": 1,
                        "stock": 20,
                        "warehouse_stock": 20,
                        "stock_available": True,
                    }],
                },
            ],
        }
        no_stockout_summary = {
            **base_summary,
            "bases": [
                {
                    **base_summary["bases"][0],
                    "materials": [{
                        **base_summary["bases"][0]["materials"][0],
                        "stockout_days": None,
                    }],
                },
                base_summary["bases"][1],
            ],
        }
        get_summary.side_effect = [
            base_summary,
            no_stockout_summary,
        ]

        for _ in range(2):
            response = app.test_client().post(
                "/api/delivery-order",
                json={
                    "api_key": "temporary-test-key",
                    "base_id": 101,
                    "material_id": 16,
                },
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.get_json()["order"],
                {
                    "destination_base": "North",
                    "resource": "Drinking Water",
                    "quantity": 20,
                    "source_base": "South",
                    "source_stock": 20,
                },
            )

    @patch("app.get_base_supply_summary")
    def test_delivery_order_falls_back_to_highest_stock_net_producer(
        self,
        get_summary,
    ):
        get_summary.return_value = {
            "bases": [
                {
                    "id": 101,
                    "name": "North",
                    "materials": [{
                        "id": 16,
                        "name": "Drinking Water",
                        "net": -2,
                        "consumption": 5,
                        "stock": 8,
                        "warehouse_stock": 8,
                        "stock_available": True,
                        "stockout_days": 3,
                    }],
                },
                {
                    "id": 102,
                    "name": "South",
                    "materials": [{
                        "id": 16,
                        "name": "Drinking Water",
                        "net": 8,
                        "consumption": 10,
                        "stock": 30,
                        "warehouse_stock": 30,
                        "stock_available": True,
                    }],
                },
                {
                    "id": 103,
                    "name": "West",
                    "materials": [{
                        "id": 16,
                        "name": "Drinking Water",
                        "net": 4,
                        "consumption": 20,
                        "stock": 75,
                        "warehouse_stock": 75,
                        "stock_available": True,
                    }],
                },
            ],
        }

        response = app.test_client().post(
            "/api/delivery-order",
            json={
                "api_key": "temporary-test-key",
                "base_id": 101,
                "material_id": 16,
            },
        )

        self.assertEqual(response.status_code, 200)
        order = response.get_json()["order"]
        self.assertEqual(order["source_base"], "West")
        self.assertEqual(order["source_stock"], 75)

    @patch("app.get_base_supply_summary")
    def test_production_delivery_order_uses_feedstock_and_output_rates(
        self,
        get_summary,
    ):
        get_summary.return_value = {
            "bases": [
                {
                    "id": 101,
                    "name": "North",
                    "production": {
                        "feedstock": [{
                            "id": 1,
                            "name": "Iron Ore",
                            "rate": 5,
                            "consumption": 5,
                            "net": -5,
                            "stock": 30,
                            "stock_available": True,
                            "stockout_days": 6,
                        }],
                        "outputs": [],
                    },
                },
                {
                    "id": 102,
                    "name": "South",
                    "production": {
                        "feedstock": [],
                        "outputs": [],
                        "materials": [{
                            "id": 1,
                            "name": "Iron Ore",
                            "production": 12,
                            "consumption": 2,
                            "net": 10,
                            "stock": 30,
                            "warehouse_stock": 20,
                            "stock_available": True,
                        }],
                    },
                },
            ],
        }

        response = app.test_client().post(
            "/api/delivery-order",
            json={
                "api_key": "temporary-test-key",
                "base_id": 101,
                "material_id": 1,
                "order_type": "production",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json()["order"],
            {
                "destination_base": "North",
                "resource": "Iron Ore",
                "quantity": 20,
                "source_base": "South",
                "source_stock": 20,
            },
        )

    @patch("api_client._get_json")
    def test_summary_fetches_limited_access_company_data(self, get_json):
        get_json.side_effect = [
            self.bases,
            self.company,
            [],
            self.game_data,
        ]

        result = get_base_supply_summary("temporary-test-key")

        self.assertEqual(len(result["bases"]), 2)
        self.assertEqual(
            [call.args[0] for call in get_json.call_args_list],
            [
                "https://api.g2.galactictycoons.com/public/company/bases",
                "https://api.g2.galactictycoons.com/public/company",
                "https://api.g2.galactictycoons.com/public/company/warehouses",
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
