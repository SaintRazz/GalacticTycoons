from flask import Flask, jsonify, render_template, request

from api_client import (
    ApiClientError,
    CommodityNotFoundError,
    RecipeChoiceRequired,
    capture_api_usage,
    get_base_supply_summary,
    get_commodity_price,
)

app = Flask(__name__)


@app.get("/")
def index():
    return render_template("index.html")


@app.post("/api/price")
def price_lookup():
    payload = request.get_json(silent=True) or {}

    commodity = str(payload.get("commodity", "")).strip()
    api_key = str(payload.get("api_key", "")).strip()
    desired_quantity = payload.get("desired_quantity")

    # Dictionary of recipe decisions already made by the user
    # during this query.
    #
    # Example:
    # {
    #     "42": 107,
    #     "61": None
    # }
    #
    # Meaning:
    # material 42 -> use recipe 107
    # material 61 -> treat as externally sourced
    recipe_choices = payload.get("recipe_choices") or {}

    if not commodity:
        return jsonify({
            "error": "Enter a commodity or product name."
        }), 400

    if not api_key:
        return jsonify({
            "error": "Enter your Galactic Tycoons API key."
        }), 400

    try:
        desired_quantity = int(desired_quantity)

    except (TypeError, ValueError):
        return jsonify({
            "error": "Enter a whole-number quantity greater than zero."
        }), 400

    if desired_quantity <= 0:
        return jsonify({
            "error": "Enter a whole-number quantity greater than zero."
        }), 400

    if not isinstance(recipe_choices, dict):
        return jsonify({
            "error": "Recipe choices must be supplied as a JSON object."
        }), 400

    with capture_api_usage() as usage:
        try:
            result = get_commodity_price(
                commodity,
                api_key,
                desired_quantity,
                recipe_choices=recipe_choices,
            )

        except RecipeChoiceRequired as choice:
            return jsonify({
                "status": "choice_required",
                "material_id": choice.material_id,
                "material_name": choice.material_name,
                "recipes": choice.options,
                **usage.response_payload(),
            }), 200

        except CommodityNotFoundError:
            return jsonify({
                "error": f'No matching commodity found for "{commodity}".',
                **usage.response_payload(),
            }), 404

        except ApiClientError as error:
            return jsonify({
                "error": str(error),
                **usage.response_payload(),
            }), error.status_code

    # Normal completed analysis.
    return jsonify({
        "status": "complete",
        "result": result,
        **usage.response_payload(),
    })


@app.post("/api/base-supply")
def base_supply_lookup():
    payload = request.get_json(silent=True) or {}

    if not isinstance(payload, dict):
        return jsonify({
            "error": "The request body must be a JSON object."
        }), 400

    api_key = str(payload.get("api_key", "")).strip()

    if not api_key:
        return jsonify({
            "error": "Enter your Limited-access Galactic Tycoons API key."
        }), 400

    with capture_api_usage() as usage:
        try:
            summary = get_base_supply_summary(api_key)

        except ApiClientError as error:
            return jsonify({
                "error": str(error),
                **usage.response_payload(),
            }), error.status_code

    return jsonify({
        "status": "complete",
        "summary": summary,
        **usage.response_payload(),
    })


@app.post("/api/delivery-order")
def delivery_order():
    payload = request.get_json(silent=True) or {}

    if not isinstance(payload, dict):
        return jsonify({
            "error": "The request body must be a JSON object."
        }), 400

    api_key = str(payload.get("api_key", "")).strip()
    base_id = payload.get("base_id")
    material_id = payload.get("material_id")
    order_type = payload.get("order_type", "maintenance")

    if not api_key:
        return jsonify({
            "error": "Enter your Limited-access Galactic Tycoons API key."
        }), 400

    if (
        not isinstance(base_id, int)
        or isinstance(base_id, bool)
        or not isinstance(material_id, int)
        or isinstance(material_id, bool)
        or order_type not in ("maintenance", "production")
    ):
        return jsonify({
            "error": "A valid base and resource are required."
        }), 400

    with capture_api_usage() as usage:
        try:
            summary = get_base_supply_summary(api_key)

        except ApiClientError as error:
            return jsonify({
                "error": str(error),
                **usage.response_payload(),
            }), error.status_code

    destination = next(
        (base for base in summary["bases"] if base["id"] == base_id),
        None,
    )
    if destination is None:
        return jsonify({
            "error": "The selected base is no longer available.",
            **usage.response_payload(),
        }), 404

    if order_type == "production":
        destination_production = destination.get("production", {})
        needed_materials = destination_production.get("feedstock", [])
    else:
        needed_materials = destination["materials"]

    needed = next(
        (material for material in needed_materials if material["id"] == material_id),
        None,
    )
    if needed is None:
        return jsonify({
            "error": "The selected resource is no longer available.",
            **usage.response_payload(),
        }), 404

    if not needed["stock_available"]:
        return jsonify({
            "error": "Warehouse stock is unavailable for the selected base.",
            **usage.response_payload(),
        }), 409

    if needed["net"] >= 0 or needed["consumption"] <= 0:
        return jsonify({
            "error": "The selected base is no longer a net consumer of this resource.",
            **usage.response_payload(),
        }), 409

    quantity = max(0, needed["consumption"] * 4 - needed["stock"])
    if quantity <= 0:
        quantity = needed["consumption"] * 4

    sources = []
    suppliers = []
    for base in summary["bases"]:
        if base["id"] == destination["id"]:
            continue

        if order_type == "production":
            production = base.get("production", {})
            available_materials = production.get(
                "materials",
                production.get("outputs", []),
            )
        else:
            available_materials = base["materials"]

        material = next(
            (
                item for item in available_materials
                if item["id"] == material_id
            ),
            None,
        )
        if (
            material is not None
            and material["stock_available"]
        ):
            sources.append((base, material))
            if material["net"] > 0:
                suppliers.append((base, material))

    if not sources:
        return jsonify({
            "error": "No other base is producing this resource.",
            **usage.response_payload(),
        }), 409

    sources_with_eight_days_supply = [
        item
        for item in sources
        if (
            item[1]["consumption"] > 0
            and item[1]["warehouse_stock"] / item[1]["consumption"] >= 8
        )
    ]
    source_pool = sources_with_eight_days_supply or suppliers
    if not source_pool:
        return jsonify({
            "error": "No other base is producing this resource.",
            **usage.response_payload(),
        }), 409

    source, source_material = max(
        source_pool,
        key=lambda item: item[1]["warehouse_stock"],
    )

    return jsonify({
        "status": "complete",
        "order": {
            "destination_base": destination["name"],
            "resource": needed["name"],
            "quantity": quantity,
            "source_base": source["name"],
            "source_stock": source_material["warehouse_stock"],
        },
        **usage.response_payload(),
    })


if __name__ == "__main__":
    app.run(
        host="127.0.0.1",
        port=5000,
        debug=False,
    )