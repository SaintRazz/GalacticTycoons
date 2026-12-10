import math
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urlsplit

import requests


API_URL = "https://api.g2.galactictycoons.com/public/exchange/mat-prices"
GAME_DATA_URL = "https://api.g2.galactictycoons.com/gamedata.json"
COMPANY_API_URL = "https://api.g2.galactictycoons.com/public/company"
REQUEST_TIMEOUT_SECONDS = 15
SUPPLY_MATERIAL_IDS = (12, 16, 17, 44, 10, 130)
API_POINT_COSTS = {
    "/public/exchange/mat-prices": 5,
    "/public/company": 7,
    "/public/company/bases": 20,
    "/public/company/warehouses": 8,
    # Game data is a static document, not a costed Swagger endpoint.
    "/gamedata.json": 0,
}

_active_api_usage = ContextVar("active_api_usage", default=None)


class ApiUsage:
    """Collect point usage and rate-limit headers for one app query."""

    def __init__(self):
        self.points_used = 0
        self.points_known = True
        self.remaining_points = None
        self.reset_seconds = None
        self.response_count = 0

    def record_response(self, url, response):
        self.response_count += 1
        point_cost = API_POINT_COSTS.get(urlsplit(url).path)
        if point_cost is None:
            self.points_known = False
        elif response.ok:
            self.points_used += point_cost

        self.remaining_points = self._integer_header(
            response,
            "Rate-Remaining",
        )
        self.reset_seconds = self._integer_header(
            response,
            "Rate-Reset",
        )

    @staticmethod
    def _integer_header(response, name):
        try:
            return int(response.headers.get(name))
        except (AttributeError, TypeError, ValueError):
            return None

    def response_payload(self):
        return {
            "api_usage": {
                "points_used": (
                    self.points_used
                    if self.points_known and self.response_count
                    else None
                ),
                "remaining_points": self.remaining_points,
                "reset_seconds": self.reset_seconds,
            },
        }


@contextmanager
def capture_api_usage():
    """Capture usage from API requests made within the current query."""

    usage = ApiUsage()
    token = _active_api_usage.set(usage)
    try:
        yield usage
    finally:
        _active_api_usage.reset(token)


class ApiClientError(Exception):
    """General error raised while communicating with Galactic Tycoons."""

    def __init__(self, message, status_code=502):
        super().__init__(message)
        self.status_code = status_code


class CommodityNotFoundError(ApiClientError):
    """Raised when the requested commodity cannot be found."""

    def __init__(self):
        super().__init__("Commodity was not found.", status_code=404)


class RecipeChoiceRequired(Exception):
    """
    Raised when a material has multiple possible production recipes
    and the user has not yet selected which recipe should be used.

    The UI can catch this condition, display the available recipes,
    and resubmit the original query with a recipe choice.
    """

    def __init__(self, material, options):
        material_name = material.get(
            "name",
            f'Material {material.get("id")}',
        )

        super().__init__(
            f'Recipe choice required for "{material_name}".'
        )

        self.material_id = material.get("id")
        self.material_name = material_name
        self.options = options


def get_commodity_price(
    commodity_name,
    api_key,
    desired_quantity=1,
    recipe_choices=None,
):
    """
    Return current market-price information and production analysis
    for a named material.

    recipe_choices is a dictionary containing recipe decisions made
    by the user during the current query.

    Example:

        {
            "42": 107,
            "61": 203,
            "88": None
        }

    Meaning:

        material 42 -> use recipe 107
        material 61 -> use recipe 203
        material 88 -> treat as externally sourced
    """

    if recipe_choices is None:
        recipe_choices = {}

    price_data = _get_json(API_URL, api_key)
    game_data = _get_json(GAME_DATA_URL, api_key)

    try:
        prices = price_data["prices"]
        materials = game_data["materials"]
        recipes = game_data["recipes"]
        buildings = game_data["buildings"]
    except (TypeError, KeyError):
        raise ApiClientError(
            "The Galactic Tycoons API returned an unexpected response."
        )

    match = _find_named_item(
        prices,
        commodity_name,
        "matName",
    )

    if not match:
        raise CommodityNotFoundError()

    current_price_cents = match.get("currentPrice")

    if (
        not isinstance(current_price_cents, (int, float))
        or current_price_cents < 0
    ):
        raise ApiClientError(
            f'No current market listing is available for '
            f'"{match.get("matName", commodity_name)}".',
            404,
        )

    material = next(
        (
            item
            for item in materials
            if item.get("id") == match.get("matId")
        ),
        None,
    )

    if not material:
        raise ApiClientError(
            "The selected material is missing from game data."
        )

    return {
        "commodity": match.get(
            "matName",
            commodity_name,
        ),
        "quantity": desired_quantity,
        "price_per_unit": current_price_cents / 100,
        "price_cents": current_price_cents,
        "total_price":
            current_price_cents * desired_quantity / 100,
        "analysis": _build_production_analysis(
            material,
            recipes,
            buildings,
            materials,
            prices,
            desired_quantity,
            recipe_choices,
        ),
    }


def get_base_supply_summary(api_key):
    """Return theoretical daily supply rates across all company bases."""

    bases = _get_json(
        f"{COMPANY_API_URL}/bases",
        api_key,
    )
    company = _get_json(
        COMPANY_API_URL,
        api_key,
    )
    warehouses = _get_json(
        f"{COMPANY_API_URL}/warehouses",
        api_key,
    )
    game_data = _get_json(
        GAME_DATA_URL,
        api_key,
    )

    return _build_base_supply_summary(
        bases,
        company,
        game_data,
        warehouses,
    )


def _build_base_supply_summary(bases, company, game_data, warehouses=None):
    """Aggregate production orders and worker consumption per day."""

    if (
        not isinstance(bases, list)
        or not isinstance(company, dict)
        or not isinstance(game_data, dict)
        or not isinstance(game_data.get("materials"), list)
        or not isinstance(game_data.get("recipes"), list)
        or not isinstance(game_data.get("buildings"), list)
        or not isinstance(game_data.get("workers"), list)
        or not isinstance(company.get("technologies"), list)
        or not isinstance(company.get("ships", []), list)
    ):
        raise ApiClientError(
            "The Galactic Tycoons API returned unexpected base data."
        )

    if any(
        not isinstance(item, dict)
        for item in (
            game_data["materials"]
            + game_data["recipes"]
            + game_data["buildings"]
            + game_data["workers"]
            + company["technologies"]
        )
    ):
        raise ApiClientError(
            "The Galactic Tycoons API returned unexpected base data."
        )

    galaxy_config = game_data.get("galaxyConfig")

    if not isinstance(galaxy_config, dict):
        raise ApiClientError(
            "The Galactic Tycoons game data is missing production settings."
        )

    materials_by_id = {
        material.get("id"): material
        for material in game_data["materials"]
    }
    recipes_by_id = {
        recipe.get("id"): recipe
        for recipe in game_data["recipes"]
    }
    buildings_by_type = {
        building.get("id"): building
        for building in game_data["buildings"]
    }
    workers_by_type = {
        worker.get("type"): worker
        for worker in game_data["workers"]
    }
    technology_levels = {
        technology.get("id"): technology.get("level", 0)
        for technology in company["technologies"]
    }

    tech_bonus_per_level = galaxy_config.get("prodBonusPerTech")

    if (
        not isinstance(tech_bonus_per_level, (int, float))
        or not math.isfinite(tech_bonus_per_level)
    ):
        raise ApiClientError(
            "The Galactic Tycoons game data is missing production settings."
        )

    target_materials = []

    for material_id in SUPPLY_MATERIAL_IDS:
        material = materials_by_id.get(material_id)

        if not material:
            raise ApiClientError(
                "The Galactic Tycoons game data is missing a workforce consumable."
            )

        target_materials.append({
            "id": material_id,
            "name": material.get("name", f"Material {material_id}"),
        })

    def empty_totals():
        return {
            material["id"]: {
                "production": 0.0,
                "production_consumption": 0.0,
                "workforce_consumption": 0.0,
                "stock": 0.0,
                "warehouse_stock": 0.0,
                "in_transit_stock": 0.0,
                "stock_available": True,
            }
            for material in target_materials
        }

    warehouse_by_id = {}
    if warehouses is not None:
        if not isinstance(warehouses, list):
            raise ApiClientError(
                "The Galactic Tycoons API returned unexpected warehouse data."
            )

        for warehouse in warehouses:
            if (
                not isinstance(warehouse, dict)
                or not isinstance(warehouse.get("id"), int)
                or isinstance(warehouse.get("id"), bool)
            ):
                raise ApiClientError(
                    "The Galactic Tycoons API returned unexpected warehouse data."
                )

            warehouse_by_id[warehouse["id"]] = warehouse

    transit_warehouses_by_planet = {}
    for ship in company.get("ships", []):
        if not isinstance(ship, dict):
            raise ApiClientError(
                "The Galactic Tycoons API returned unexpected ship data."
            )

        flight = ship.get("flight")
        if flight is None:
            continue
        if not isinstance(flight, dict):
            raise ApiClientError(
                "The Galactic Tycoons API returned unexpected ship flight data."
            )

        flight_type = flight.get("type")
        if flight_type is not None and (
            not isinstance(flight_type, int)
            or isinstance(flight_type, bool)
        ):
            raise ApiClientError(
                "The Galactic Tycoons API returned unexpected ship flight data."
            )
        if flight_type in (0, 3):
            continue

        destination_planet_id = flight.get("destPId")
        warehouse_id = ship.get("warehouseId")
        if (
            not isinstance(destination_planet_id, int)
            or isinstance(destination_planet_id, bool)
            or not isinstance(warehouse_id, int)
            or isinstance(warehouse_id, bool)
        ):
            raise ApiClientError(
                "The Galactic Tycoons API returned incomplete ship cargo data."
            )

        ship_warehouse = warehouse_by_id.get(warehouse_id)
        if ship_warehouse is None:
            raise ApiClientError(
                "A ship in transit references a warehouse missing from company data."
            )
        if ship_warehouse.get("type") != 2:
            raise ApiClientError(
                "A ship in transit references a non-ship warehouse."
            )

        transit_warehouses_by_planet.setdefault(
            destination_planet_id,
            [],
        ).append(ship_warehouse)

    def add_warehouse_stock(
        warehouse,
        totals,
        inventory,
        in_transit=False,
    ):
        stored_materials = warehouse.get("mats", [])
        if not isinstance(stored_materials, list):
            raise ApiClientError(
                "The Galactic Tycoons API returned unexpected warehouse data."
            )

        for item in stored_materials:
            if not isinstance(item, dict):
                raise ApiClientError(
                    "The Galactic Tycoons API returned unexpected warehouse data."
                )

            material_id = item.get("id")
            amount = item.get("am")
            if (
                not isinstance(material_id, int)
                or isinstance(material_id, bool)
                or not isinstance(amount, (int, float))
                or not math.isfinite(amount)
                or amount < 0
            ):
                raise ApiClientError(
                    "The Galactic Tycoons API returned invalid warehouse inventory."
                )

            inventory_amounts = inventory.setdefault(
                material_id,
                {
                    "stock": 0.0,
                    "warehouse_stock": 0.0,
                    "in_transit_stock": 0.0,
                },
            )
            inventory_amounts["stock"] += amount
            if in_transit:
                inventory_amounts["in_transit_stock"] += amount
            else:
                inventory_amounts["warehouse_stock"] += amount
                if material_id in totals:
                    totals[material_id]["warehouse_stock"] += amount

            if material_id in totals:
                totals[material_id]["stock"] += amount
                if in_transit:
                    totals[material_id]["in_transit_stock"] += amount

    def add_production_rate(totals, material_id, rate_type, rate):
        material_rates = totals.setdefault(
            material_id,
            {
                "output": 0.0,
                "feedstock": 0.0,
            },
        )
        material_rates[rate_type] += rate

    def format_production_totals(
        totals,
        inventory,
        inventory_available,
        workforce_rates,
        rate_events,
    ):
        feedstock = []
        outputs = []
        all_materials = []

        for material_id, rates in totals.items():
            material = materials_by_id.get(material_id, {})
            name = material.get("name", f"Material {material_id}")
            inventory_amounts = inventory.get(
                material_id,
                {
                    "stock": 0.0,
                    "warehouse_stock": 0.0,
                    "in_transit_stock": 0.0,
                },
            )
            consumption_rate = (
                rates["feedstock"]
                + workforce_rates.get(material_id, 0)
            )
            net_rate = rates["output"] - consumption_rate
            all_materials.append({
                "id": material_id,
                "name": name,
                "production": rates["output"],
                "consumption": consumption_rate,
                "net": net_rate,
                "stock_available": inventory_available,
                "stock": inventory_amounts["stock"],
                "warehouse_stock": inventory_amounts["warehouse_stock"],
                "in_transit_stock": inventory_amounts["in_transit_stock"],
            })

            if (
                material_id not in SUPPLY_MATERIAL_IDS
                and rates["feedstock"] > 0
                and rates["output"] == 0
            ):
                feedstock.append({
                    "id": material_id,
                    "name": name,
                    "rate": rates["feedstock"],
                    "production": rates["output"],
                    "consumption": consumption_rate,
                    "net": net_rate,
                    "stock_available": inventory_available,
                    "stock": inventory_amounts["stock"],
                    "warehouse_stock": inventory_amounts["warehouse_stock"],
                    "in_transit_stock": (
                        inventory_amounts["in_transit_stock"]
                    ),
                    "stockout_days": (
                        estimate_stockout_days(
                            inventory_amounts["stock"],
                            net_rate,
                            rate_events.get(material_id, {}),
                        )
                        if inventory_available
                        else None
                    ),
                })
            elif rates["output"] > 0 and rates["feedstock"] == 0:
                outputs.append({
                    "id": material_id,
                    "name": name,
                    "rate": rates["output"],
                    "production": rates["output"],
                    "consumption": consumption_rate,
                    "net": net_rate,
                    "stock_available": inventory_available,
                    "stock": inventory_amounts["stock"],
                    "warehouse_stock": inventory_amounts["warehouse_stock"],
                    "in_transit_stock": (
                        inventory_amounts["in_transit_stock"]
                    ),
                })

        def sort_by_name(item):
            return item["name"].casefold()

        return {
            "feedstock": sorted(feedstock, key=sort_by_name),
            "outputs": sorted(outputs, key=sort_by_name),
            "materials": sorted(all_materials, key=sort_by_name),
        }

    def estimate_stockout_days(stock, net_rate, rate_events):
        current_day = 0.0
        current_stock = stock
        current_rate = net_rate

        for event_day in sorted(rate_events):
            elapsed = event_day - current_day

            if current_rate < 0:
                time_to_stockout = current_stock / -current_rate
                if time_to_stockout <= elapsed:
                    return current_day + time_to_stockout

            current_stock += current_rate * elapsed
            current_day = event_day
            current_rate += rate_events[event_day]

        if current_rate < 0:
            return current_day + current_stock / -current_rate

        return None

    def format_material_totals(totals, rate_events):
        formatted = []

        for material in target_materials:
            rates = totals[material["id"]]
            consumption = (
                rates["production_consumption"]
                + rates["workforce_consumption"]
            )

            net = rates["production"] - consumption
            formatted.append({
                **material,
                **rates,
                "consumption": consumption,
                "net": net,
                "four_day_stock_target": (
                    consumption * 4
                    if rates["stock_available"]
                    else None
                ),
                "additional_stock_needed": (
                    max(0, consumption * 4 - rates["stock"])
                    if rates["stock_available"]
                    else None
                ),
                "stockout_days": (
                    estimate_stockout_days(
                        rates["stock"],
                        net,
                        rate_events.get(material["id"], {}),
                    )
                    if rates["stock_available"]
                    else None
                ),
            })

        return formatted

    company_totals = empty_totals()
    company_rate_events = {}
    company_inventory = {}
    company_inventory_available = True
    company_workforce_rates = {}
    company_production_totals = {}
    base_summaries = []

    for base in bases:
        if not isinstance(base, dict):
            raise ApiClientError(
                "The Galactic Tycoons API returned unexpected base data."
            )

        base_totals = empty_totals()
        base_rate_events = {}
        base_inventory = {}
        base_inventory_available = True
        base_workforce_rates = {}
        base_production_totals = {}
        workforce = base.get("workforce")

        if not isinstance(workforce, dict):
            raise ApiClientError(
                "The Galactic Tycoons API returned unexpected workforce data."
            )

        consumption_materials = workforce.get("consumptionMaterials", [])

        if not isinstance(consumption_materials, list):
            raise ApiClientError(
                "The Galactic Tycoons API returned unexpected workforce data."
            )

        for item in consumption_materials:
            if not isinstance(item, dict):
                raise ApiClientError(
                    "The Galactic Tycoons API returned unexpected workforce data."
                )

            material_id = item.get("matId")
            rate = item.get("rate")
            if (
                not isinstance(rate, (int, float))
                or not math.isfinite(rate)
                or rate < 0
            ):
                raise ApiClientError(
                    "The Galactic Tycoons API returned an invalid consumption rate."
                )

            base_workforce_rates[material_id] = (
                base_workforce_rates.get(material_id, 0)
                + rate
            )

            if material_id in base_totals:
                base_totals[material_id][
                    "workforce_consumption"
                ] += rate

        consumable_status = {
            item.get("matId"): item.get("isEating", False) is True
            for item in consumption_materials
        }

        building_slots = base.get("buildingSlots", [])
        production_orders = base.get("productionOrders", [])

        if (
            not isinstance(building_slots, list)
            or not isinstance(production_orders, list)
        ):
            raise ApiClientError(
                "The Galactic Tycoons API returned unexpected production data."
            )

        warehouse = base.get("warehouse")
        if warehouse is None:
            base_inventory_available = False
            for rates in base_totals.values():
                rates["stock_available"] = False
        else:
            if not isinstance(warehouse, dict):
                raise ApiClientError(
                    "The Galactic Tycoons API returned unexpected warehouse data."
                )

            add_warehouse_stock(
                warehouse,
                base_totals,
                base_inventory,
            )

        for ship_warehouse in transit_warehouses_by_planet.get(
            base.get("planetId"),
            [],
        ):
            add_warehouse_stock(
                ship_warehouse,
                base_totals,
                base_inventory,
                in_transit=True,
            )

        building_levels = {}
        building_conditions = {}

        for slot in building_slots:
            if slot is None:
                continue

            if not isinstance(slot, dict):
                raise ApiClientError(
                    "The Galactic Tycoons API returned a building slot as "
                    f"{type(slot).__name__}; expected an object."
                )

            building = slot.get("building")
            if not isinstance(building, dict):
                continue

            building_type = building.get("type")
            level = building.get("level", 0)
            condition = building.get("cond", 1)

            invalid_fields = []

            if not isinstance(building_type, int):
                invalid_fields.append("type")

            if (
                not isinstance(level, (int, float))
                or not math.isfinite(level)
                or level < 0
            ):
                invalid_fields.append("level")

            if (
                not isinstance(condition, (int, float))
                or not math.isfinite(condition)
                or condition < 0
            ):
                if isinstance(condition, (int, float)):
                    invalid_fields.append(
                        f"cond={condition!r} (expected >=0)"
                    )
                else:
                    invalid_fields.append(
                        f"cond type={type(condition).__name__} "
                        "(expected nonnegative number)"
                    )

            if invalid_fields:
                raise ApiClientError(
                    "The Galactic Tycoons API returned invalid building "
                    f"field(s): {', '.join(invalid_fields)}."
                )

            building_levels[building_type] = (
                building_levels.get(building_type, 0) + level
            )
            building_conditions.setdefault(
                building_type,
                [],
            ).append(min(condition + 0.2, 1))

        orders_by_building = {}

        for order in production_orders:
            if not isinstance(order, dict):
                raise ApiClientError(
                    "The Galactic Tycoons API returned unexpected production data."
                )

            recipe = recipes_by_id.get(order.get("rId"))

            if not recipe:
                raise ApiClientError(
                    "A production order references a recipe missing from game data."
                )

            building_type = recipe.get("producedIn")
            orders_by_building.setdefault(
                building_type,
                [],
            ).append((recipe, order))

        worker_counts = workforce.get("workersCount", [])
        worker_needs = workforce.get("workersNeeded", [])
        worker_satisfaction = workforce.get("workersSatisfaction", [])

        if not all(
            isinstance(values, list)
            for values in (
                worker_counts,
                worker_needs,
                worker_satisfaction,
            )
        ):
            raise ApiClientError(
                "The Galactic Tycoons API returned unexpected workforce data."
            )

        for building_type, orders in orders_by_building.items():
            total_level = building_levels.get(building_type, 0)
            building_data = buildings_by_type.get(building_type)

            if total_level <= 0 or not building_data:
                continue

            worker_requirements = building_data.get("workersNeeded") or []

            if not isinstance(worker_requirements, list):
                raise ApiClientError(
                    "The Galactic Tycoons game data returned invalid building workforce data."
                )

            staffed_productivity = []
            essential_fulfillment = []

            for worker_type, required in enumerate(worker_requirements):
                if (
                    not isinstance(required, (int, float))
                    or not math.isfinite(required)
                    or required < 0
                ):
                    raise ApiClientError(
                        "The Galactic Tycoons game data returned invalid building workforce data."
                    )

                if required <= 0:
                    continue

                try:
                    count = worker_counts[worker_type]
                    needed = worker_needs[worker_type]
                    satisfaction = worker_satisfaction[worker_type]
                except IndexError as error:
                    raise ApiClientError(
                        "The Galactic Tycoons API returned incomplete workforce data."
                    ) from error

                if (
                    not isinstance(count, (int, float))
                    or not isinstance(needed, (int, float))
                    or not isinstance(satisfaction, (int, float))
                    or not all(
                        math.isfinite(value)
                        for value in (count, needed, satisfaction)
                    )
                    or count < 0
                    or needed < 0
                    or not 0 <= satisfaction <= 1
                ):
                    raise ApiClientError(
                        "The Galactic Tycoons API returned invalid workforce data."
                    )

                worker_fill = min(count / needed, 1) if needed > 0 else 0
                staffed_productivity.append(
                    satisfaction * worker_fill
                )

                if count > 0:
                    worker_data = workers_by_type.get(worker_type + 1)

                    if not isinstance(worker_data, dict):
                        raise ApiClientError(
                            "The Galactic Tycoons game data returned invalid worker information."
                        )

                    consumables = worker_data.get("consumables", [])

                    if not isinstance(consumables, list):
                        raise ApiClientError(
                            "The Galactic Tycoons game data returned invalid worker information."
                        )

                    essential_items = [
                        item
                        for item in consumables
                        if isinstance(item, dict)
                        and item.get("essential") is True
                    ]

                    if essential_items:
                        fulfilled = sum(
                            consumable_status.get(
                                item.get("matId"),
                                False,
                            )
                            for item in essential_items
                        )
                        essential_fulfillment.append(
                            fulfilled / len(essential_items)
                        )

            worker_productivity = (
                sum(staffed_productivity) / len(staffed_productivity)
                if staffed_productivity
                else 0
            )
            condition_values = building_conditions.get(
                building_type,
                [],
            )
            condition_productivity = (
                sum(condition_values) / len(condition_values)
                if condition_values
                else 1
            )
            specialization = building_data.get("specialization", 0)
            research_level = technology_levels.get(specialization, 0)

            if (
                not isinstance(research_level, (int, float))
                or not math.isfinite(research_level)
                or research_level < 0
            ):
                raise ApiClientError(
                    "The Galactic Tycoons API returned invalid company research data."
                )

            productivity = (
                worker_productivity
                * condition_productivity
                * (
                    1
                    + research_level
                    * tech_bonus_per_level
                    / 100
                    * (
                        sum(essential_fulfillment)
                        / len(essential_fulfillment)
                        if essential_fulfillment
                        else 1
                    )
                )
            )

            cycle_times = [
                recipe.get("timeMinutes")
                for recipe, _ in orders
            ]

            if any(
                not isinstance(duration, (int, float))
                or not math.isfinite(duration)
                or duration <= 0
                for duration in cycle_times
            ):
                raise ApiClientError(
                    "The Galactic Tycoons API returned invalid recipe timing data."
                )

            average_cycle_seconds = (
                sum(cycle_times) / len(cycle_times) * 60
            )
            cycles_per_order_per_day = (
                86400
                / average_cycle_seconds
                * total_level
                * productivity
                / len(orders)
            )

            for recipe, order in orders:
                queued_amount = order.get("amt", 65535)
                if (
                    not isinstance(queued_amount, int)
                    or isinstance(queued_amount, bool)
                    or queued_amount <= 0
                ):
                    raise ApiClientError(
                        "The Galactic Tycoons API returned an invalid production queue amount."
                    )

                output = recipe.get("output", {})

                if not isinstance(output, dict):
                    raise ApiClientError(
                        "The Galactic Tycoons API returned invalid recipe output data."
                    )

                output_id = output.get("id", output.get("i"))
                output_amount = output.get(
                    "a",
                    output.get("am", 0),
                )

                if (
                    not isinstance(output_amount, (int, float))
                    or not math.isfinite(output_amount)
                    or output_amount < 0
                ):
                    raise ApiClientError(
                        "The Galactic Tycoons API returned invalid recipe output data."
                    )

                order_rate_changes = {}
                output_rate = output_amount * cycles_per_order_per_day
                order_rate_changes[output_id] = output_rate
                add_production_rate(
                    base_production_totals,
                    output_id,
                    "output",
                    output_rate,
                )
                if output_id in base_totals:
                    base_totals[output_id][
                        "production"
                    ] += output_rate
                    order_rate_changes[output_id] = output_rate

                inputs = recipe.get("inputs", [])

                if not isinstance(inputs, list):
                    raise ApiClientError(
                        "The Galactic Tycoons API returned invalid recipe inputs."
                    )

                for item in inputs:
                    if not isinstance(item, dict):
                        raise ApiClientError(
                            "The Galactic Tycoons API returned invalid recipe inputs."
                        )

                    input_id = item.get("id", item.get("i"))
                    input_amount = item.get(
                        "a",
                        item.get("am", 0),
                    )

                    if (
                        not isinstance(input_amount, (int, float))
                        or not math.isfinite(input_amount)
                        or input_amount < 0
                    ):
                        raise ApiClientError(
                            "The Galactic Tycoons API returned invalid recipe inputs."
                        )

                    input_rate = input_amount * cycles_per_order_per_day
                    order_rate_changes[input_id] = (
                        order_rate_changes.get(input_id, 0)
                        - input_rate
                    )

                    if input_id in base_totals:
                        base_totals[input_id][
                            "production_consumption"
                        ] += input_rate

                    add_production_rate(
                        base_production_totals,
                        input_id,
                        "feedstock",
                        input_rate,
                    )

                if queued_amount != 65535 and cycles_per_order_per_day > 0:
                    completion_day = (
                        queued_amount / cycles_per_order_per_day
                    )
                    for material_id, rate_change in order_rate_changes.items():
                        day_events = base_rate_events.setdefault(
                            material_id,
                            {},
                        )
                        day_events[completion_day] = (
                            day_events.get(completion_day, 0)
                            - rate_change
                        )

        for material_id, rates in base_totals.items():
            for rate_name in (
                "production",
                "production_consumption",
                "workforce_consumption",
                "stock",
                "warehouse_stock",
                "in_transit_stock",
            ):
                company_totals[material_id][rate_name] += rates[rate_name]

            if not rates["stock_available"]:
                company_totals[material_id]["stock_available"] = False

        for material_id, events in base_rate_events.items():
            company_events = company_rate_events.setdefault(
                material_id,
                {},
            )
            for event_day, rate_change in events.items():
                company_events[event_day] = (
                    company_events.get(event_day, 0)
                    + rate_change
                )

        if not base_inventory_available:
            company_inventory_available = False

        for material_id, amounts in base_inventory.items():
            company_amounts = company_inventory.setdefault(
                material_id,
                {
                    "stock": 0.0,
                    "warehouse_stock": 0.0,
                    "in_transit_stock": 0.0,
                },
            )
            company_amounts["stock"] += amounts["stock"]
            company_amounts["warehouse_stock"] += amounts["warehouse_stock"]
            company_amounts["in_transit_stock"] += (
                amounts["in_transit_stock"]
            )

        for material_id, rate in base_workforce_rates.items():
            company_workforce_rates[material_id] = (
                company_workforce_rates.get(material_id, 0)
                + rate
            )

        for material_id, rates in base_production_totals.items():
            company_rates = company_production_totals.setdefault(
                material_id,
                {
                    "output": 0.0,
                    "feedstock": 0.0,
                },
            )
            company_rates["output"] += rates["output"]
            company_rates["feedstock"] += rates["feedstock"]

        base_summaries.append({
            "id": base.get("id"),
            "name": base.get("name", f'Base {base.get("id", "")}'),
            "production": format_production_totals(
                base_production_totals,
                base_inventory,
                base_inventory_available,
                base_workforce_rates,
                base_rate_events,
            ),
            "materials": format_material_totals(
                base_totals,
                base_rate_events,
            ),
        })

    base_names_by_planet = {
        base.get("planetId"): base.get(
            "name",
            f'Base {base.get("id", "")}',
        )
        for base in bases
        if isinstance(base, dict)
    }
    deliveries = []
    for ship in company.get("ships", []):
        flight = ship.get("flight")
        if flight is None or flight.get("type") in (0, 3):
            continue

        ship_warehouse = warehouse_by_id[ship["warehouseId"]]
        destination_planet_id = flight["destPId"]
        manifest = [
            {
                "name": materials_by_id.get(
                    item["id"],
                    {"name": f'Material {item["id"]}'},
                )["name"],
                "quantity": item["am"],
            }
            for item in ship_warehouse.get("mats", [])
        ]
        ship_name = ship.get("name") or ship.get("shipName")
        if not ship_name:
            ship_name = f'Ship {ship.get("id", "")}'.strip()

        deliveries.append({
            "name": ship_name,
            "manifest": manifest,
            "destination": base_names_by_planet.get(
                destination_planet_id,
                f"Planet {destination_planet_id}",
            ),
        })

    return {
        "materials": format_material_totals(
            company_totals,
            company_rate_events,
        ),
        "production": format_production_totals(
            company_production_totals,
            company_inventory,
            company_inventory_available,
            company_workforce_rates,
            company_rate_events,
        ),
        "bases": base_summaries,
        "deliveries": deliveries,
    }


def _get_json(url, api_key):
    """Perform an authenticated GET request and return parsed JSON."""

    try:
        response = requests.get(
            url,
            headers={
                "Authorization": f"Bearer {api_key}"
            },
            timeout=REQUEST_TIMEOUT_SECONDS,
        )

    except requests.RequestException as error:
        raise ApiClientError(
            "Could not connect to the Galactic Tycoons API."
        ) from error

    usage = _active_api_usage.get()
    if usage is not None:
        usage.record_response(url, response)

    if not response.ok:

        if response.status_code == 401:
            raise ApiClientError(
                "The API key was rejected by Galactic Tycoons.",
                401,
            )

        if response.status_code == 403:
            raise ApiClientError(
                "This request requires a Limited-access Galactic Tycoons API key.",
                403,
            )

        if response.status_code == 429:
            raise ApiClientError(
                "The Galactic Tycoons API rate limit was reached.",
                502,
            )

        raise ApiClientError(
            "The Galactic Tycoons API returned an error.",
            502,
        )

    try:
        return response.json()

    except ValueError as error:
        raise ApiClientError(
            "The Galactic Tycoons API returned invalid JSON."
        ) from error


def _find_named_item(items, requested_name, name_key):
    """
    Find an item by name.

    Exact case-insensitive matches are preferred.
    If none exists, the first partial match is returned.
    """

    requested = requested_name.casefold()

    exact_match = next(
        (
            item
            for item in items
            if str(
                item.get(name_key, "")
            ).casefold() == requested
        ),
        None,
    )

    return exact_match or next(
        (
            item
            for item in items
            if requested
            in str(
                item.get(name_key, "")
            ).casefold()
        ),
        None,
    )


def _build_production_analysis(
    material,
    recipes,
    buildings,
    materials,
    prices,
    desired_quantity=1,
    recipe_choices=None,
):
    """
    Build the production analysis for the requested material.

    Unlike the earlier implementation, this analyzes only ONE recipe
    path at each decision point.

    If multiple recipes exist and no choice has yet been supplied,
    RecipeChoiceRequired is raised.
    """

    if recipe_choices is None:
        recipe_choices = {}

    material_by_id = {
        item.get("id"): item
        for item in materials
    }

    building_by_id = {
        item.get("id"): item
        for item in buildings
    }

    price_by_id = {
        item.get("matId"): item
        for item in prices
    }

    recipes_by_output = {}

    for recipe in recipes:
        output_id = recipe.get(
            "output",
            {},
        ).get("id")

        recipes_by_output.setdefault(
            output_id,
            [],
        ).append(recipe)

    material_id = material.get("id")

    matching_recipes = recipes_by_output.get(
        material_id,
        [],
    )

    # Select the one recipe path that should be used.
    #
    # This may raise RecipeChoiceRequired if more than one exists.
    selected_recipe = _select_recipe(
        material_id,
        matching_recipes,
        material_by_id,
        building_by_id,
        recipe_choices,
    )

    # If no recipe exists, or the user explicitly chose "None",
    # the queried material itself is considered external/basal.
    if selected_recipe is None:

        market_item = price_by_id.get(
            material_id,
            {},
        )

        resource = _build_priced_resource(
            material_id,
            desired_quantity,
            material_by_id,
            market_item,
            classification="external",
        )

        grand_total = (
            resource["total_price"]
            if resource["total_price"] is not None
            else 0
        )

        return {
            "source": (
                "extraction"
                if material.get("source") == 1
                else "external"
            ),
            "is_basic_resource": True,
            "recipes": [],
            "basal_resources": {
                "resources": [resource],
                "grand_total": grand_total,
            },
            "facilities": [],
        }

    output_amount = _amount(
        selected_recipe.get("output")
    )

    production_batches = (
        max(
            1,
            math.ceil(
                desired_quantity / output_amount
            ),
        )
        if output_amount
        else 1
    )

    building = building_by_id.get(
        selected_recipe.get("producedIn"),
        {},
    )

    building_name = building.get(
        "name",
        f'Building {selected_recipe.get("producedIn")}',
    )

    inputs = []

    for item in selected_recipe.get("inputs", []):

        input_amount = _amount(item)

        input_material = material_by_id.get(
            item.get("id"),
            {},
        )

        inputs.append({
            "id": item.get("id"),
            "name": input_material.get(
                "name",
                f'Material {item.get("id")}',
            ),
            "amount": input_amount,
            "per_unit": (
                input_amount / output_amount
                if output_amount
                else 0
            ),
            "total":
                input_amount * production_batches,
            "recipes":
                _build_dependency_recipes(
                    item.get("id"),
                    recipes_by_output,
                    material_by_id,
                    building_by_id,
                    recipe_choices,
                    set(),
                ),
        })

    basal_resources = _aggregate_basal_resources(
        selected_recipe,
        production_batches,
        recipes_by_output,
        material_by_id,
        building_by_id,
        price_by_id,
        recipe_choices,
        set(),
    )

    facilities = set(
        basal_resources.get(
            "facilities",
            [],
        )
    )

    # The top-level production building is required as well.
    if building_name:
        facilities.add(building_name)

    recipe_result = {
        "recipe_id": selected_recipe.get("id"),
        "building": building_name,
        "inputs": inputs,
        "output_amount": output_amount,
        "production_batches": production_batches,
        "required_technology":
            selected_recipe.get("reqTech", 0),
        "basal_resources": {
            "resources":
                basal_resources["resources"],
            "grand_total":
                basal_resources["grand_total"],
        },
    }

    return {
        "source": (
            "extraction"
            if material.get("source") == 1
            else "crafting"
        ),
        "is_basic_resource":
            not selected_recipe.get("inputs"),
        "recipes": [recipe_result],
        "basal_resources": {
            "resources":
                basal_resources["resources"],
            "grand_total":
                basal_resources["grand_total"],
        },
        "facilities": sorted(facilities),
    }


def _select_recipe(
    material_id,
    material_recipes,
    material_by_id,
    building_by_id,
    recipe_choices,
):
    """
    Decide which production recipe should be used for a material.

    Rules:

    - No recipes:
        return None.

    - Exactly one recipe:
        use it automatically.

    - Multiple recipes:
        require user selection.

    - User selects None/"none":
        treat the material as externally sourced for this query.
    """

    material = material_by_id.get(
        material_id,
        {},
    )

    if not material_recipes:
        return None

    if len(material_recipes) == 1:
        return material_recipes[0]

    # JSON object keys generally arrive as strings.
    # Supporting both string and integer keys makes the function
    # easier to use from Python as well.
    missing = object()

    choice = recipe_choices.get(
        str(material_id),
        recipe_choices.get(
            material_id,
            missing,
        ),
    )

    # No decision has yet been supplied.
    if choice is missing:

        options = []

        for recipe in material_recipes:

            building = building_by_id.get(
                recipe.get("producedIn"),
                {},
            )

            recipe_inputs = []

            for item in recipe.get("inputs", []):

                input_material = material_by_id.get(
                    item.get("id"),
                    {},
                )

                recipe_inputs.append({
                    "id": item.get("id"),
                    "name": input_material.get(
                        "name",
                        f'Material {item.get("id")}',
                    ),
                    "amount": _amount(item),
                })

            options.append({
                "recipe_id": recipe.get("id"),
                "building": building.get(
                    "name",
                    f'Building {recipe.get("producedIn")}',
                ),
                "output_amount":
                    _amount(
                        recipe.get("output")
                    ),
                "required_technology":
                    recipe.get("reqTech", 0),
                "inputs": recipe_inputs,
            })

        raise RecipeChoiceRequired(
            material,
            options,
        )

    # Explicitly choosing None means:
    # this company cannot or does not wish to produce this material
    # internally for the current query.
    if choice is None:
        return None

    if (
        isinstance(choice, str)
        and choice.casefold() == "none"
    ):
        return None

    selected = next(
        (
            recipe
            for recipe in material_recipes
            if str(
                recipe.get("id")
            ) == str(choice)
        ),
        None,
    )

    if selected is None:
        raise ApiClientError(
            f'Invalid recipe choice for '
            f'"{material.get("name", material_id)}".'
        )

    return selected


def _amount(item):
    """Read a quantity stored as either 'am' or 'a'."""

    return (
        item.get(
            "am",
            item.get("a", 0),
        )
        if item
        else 0
    )


def _aggregate_basal_resources(
    recipe,
    batches,
    recipes_by_output,
    material_by_id,
    building_by_id,
    price_by_id,
    recipe_choices,
    visited,
):
    """
    Reduce the SELECTED production path to its final raw/external
    resources.

    Unselected alternative recipes are never decomposed.
    """

    totals = {}

    externalized = set()
    extracted = set()
    facilities = set()

    for input_item in recipe.get(
        "inputs",
        [],
    ):

        _add_basal_requirement(
            input_item.get("id"),
            _amount(input_item) * batches,
            recipes_by_output,
            material_by_id,
            building_by_id,
            totals,
            externalized,
            extracted,
            facilities,
            recipe_choices,
            visited,
        )

    resources = []
    grand_total = 0

    for material_id, quantity in totals.items():

        market_item = price_by_id.get(
            material_id,
            {},
        )

        if material_id in externalized:
            classification = "external"

        elif material_id in extracted:
            classification = "basal"

        else:
            classification = "basal"

        resource = _build_priced_resource(
            material_id,
            quantity,
            material_by_id,
            market_item,
            classification,
        )

        if resource["total_price"] is not None:
            grand_total += resource[
                "total_price"
            ]

        resources.append(resource)

    resources.sort(
        key=lambda item: item["name"]
    )

    return {
        "resources": resources,
        "grand_total": grand_total,
        "facilities": sorted(facilities),
    }


def _add_basal_requirement(
    material_id,
    quantity,
    recipes_by_output,
    material_by_id,
    building_by_id,
    totals,
    externalized,
    extracted,
    facilities,
    recipe_choices,
    visited,
):
    """
    Recursively decompose one material.

    The recursion stops when:

    1. no recipe exists;
    2. the user selected "None";
    3. the selected recipe has no inputs.

    In case 1 or 2, the material is treated as externally sourced.

    In case 3, it is treated as a raw/basal extracted resource and
    the corresponding extraction facility is recorded.
    """

    if material_id in visited:
        return

    material_recipes = recipes_by_output.get(
        material_id,
        [],
    )

    # If multiple recipes exist this may raise
    # RecipeChoiceRequired and halt the current analysis.
    selected_recipe = _select_recipe(
        material_id,
        material_recipes,
        material_by_id,
        building_by_id,
        recipe_choices,
    )

    # No selected recipe:
    #
    # - no recipe exists, or
    # - user explicitly selected "None".
    #
    # In either case this becomes an externally obtained input.
    if selected_recipe is None:

        totals[material_id] = (
            totals.get(material_id, 0)
            + quantity
        )

        externalized.add(material_id)
        return

    building = building_by_id.get(
        selected_recipe.get("producedIn"),
        {},
    )

    building_name = building.get(
        "name",
        f'Building {selected_recipe.get("producedIn")}',
    )

    if building_name:
        facilities.add(building_name)

    inputs = selected_recipe.get(
        "inputs",
        [],
    )

    # A valid recipe with no inputs represents a basal extraction
    # step such as mining/farming/etc.
    if not inputs:

        totals[material_id] = (
            totals.get(material_id, 0)
            + quantity
        )

        extracted.add(material_id)
        return

    output_amount = _amount(
        selected_recipe.get("output")
    )

    if not output_amount:

        totals[material_id] = (
            totals.get(material_id, 0)
            + quantity
        )

        externalized.add(material_id)
        return

    recipe_batches = math.ceil(
        quantity / output_amount
    )

    next_visited = (
        visited | {material_id}
    )

    for input_item in inputs:

        _add_basal_requirement(
            input_item.get("id"),
            _amount(input_item)
            * recipe_batches,
            recipes_by_output,
            material_by_id,
            building_by_id,
            totals,
            externalized,
            extracted,
            facilities,
            recipe_choices,
            next_visited,
        )


def _build_dependency_recipes(
    material_id,
    recipes_by_output,
    material_by_id,
    building_by_id,
    recipe_choices,
    visited,
):
    """
    Build the dependency tree for ONLY the selected recipe path.

    If multiple recipes exist and the user has not chosen one,
    RecipeChoiceRequired is raised.

    Unselected recipes are not recursively expanded.
    """

    if material_id in visited:
        return []

    material_recipes = recipes_by_output.get(
        material_id,
        [],
    )

    selected_recipe = _select_recipe(
        material_id,
        material_recipes,
        material_by_id,
        building_by_id,
        recipe_choices,
    )

    # External / explicitly unavailable material.
    if selected_recipe is None:
        return []

    next_visited = (
        visited | {material_id}
    )

    building = building_by_id.get(
        selected_recipe.get("producedIn"),
        {},
    )

    dependency_inputs = []

    for item in selected_recipe.get(
        "inputs",
        [],
    ):

        input_material = material_by_id.get(
            item.get("id"),
            {},
        )

        dependency_inputs.append({
            "id": item.get("id"),
            "name": input_material.get(
                "name",
                f'Material {item.get("id")}',
            ),
            "amount": _amount(item),
            "recipes":
                _build_dependency_recipes(
                    item.get("id"),
                    recipes_by_output,
                    material_by_id,
                    building_by_id,
                    recipe_choices,
                    next_visited,
                ),
        })

    return [{
        "recipe_id":
            selected_recipe.get("id"),

        "building":
            building.get(
                "name",
                f'Building {selected_recipe.get("producedIn")}',
            ),

        "output_amount":
            _amount(
                selected_recipe.get("output")
            ),

        "required_technology":
            selected_recipe.get(
                "reqTech",
                0,
            ),

        "inputs":
            dependency_inputs,

        "is_basic_resource":
            not selected_recipe.get("inputs"),
    }]


def _build_priced_resource(
    material_id,
    quantity,
    material_by_id,
    market_item,
    classification,
):
    """
    Build the final display object for one basal/external resource,
    including its current market price and total market value.
    """

    material = material_by_id.get(
        material_id,
        {},
    )

    unit_price_cents = market_item.get(
        "currentPrice"
    )

    unit_price = (
        unit_price_cents / 100
        if isinstance(
            unit_price_cents,
            (int, float),
        )
        and unit_price_cents >= 0
        else None
    )

    total_price = (
        quantity * unit_price
        if unit_price is not None
        else None
    )

    return {
        "id": material_id,

        "name": material.get(
            "name",
            f"Material {material_id}",
        ),

        "quantity": quantity,

        "classification":
            classification,

        "unit_price":
            unit_price,

        "total_price":
            total_price,
    }