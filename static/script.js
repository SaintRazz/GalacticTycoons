const form = document.querySelector("#price-form");
const output = document.querySelector("#output");
const submitButton = document.querySelector("#submit-button");
const baseForm = document.querySelector("#base-form");
const supplyOutput = document.querySelector("#supply-output");
const baseSubmitButton = document.querySelector("#base-submit-button");
const refreshPriceButton = document.querySelector("#refresh-price-button");
const refreshSupplyButton = document.querySelector("#refresh-supply-button");
const sessionKeyStatus = document.querySelector("#session-key-status");
const apiUsageStatus = document.querySelector("#api-usage-status");
const changeApiKeyButton = document.querySelector("#change-api-key-button");
const marketKeyEntry = document.querySelector("#market-key-entry");
const baseKeyEntry = document.querySelector("#base-key-entry");
const pageTitle = document.querySelector("#page-title");
const pageIntro = document.querySelector("#page-intro");
const marketTab = document.querySelector("#market-tab");
const baseTab = document.querySelector("#base-tab");
const deliveriesTab = document.querySelector("#deliveries-tab");
const marketPanel = document.querySelector("#market-panel");
const basePanel = document.querySelector("#base-panel");
const deliveriesPanel = document.querySelector("#deliveries-panel");
const deliveryOrdersOutput = document.querySelector("#delivery-orders");
const activeDeliveriesOutput = document.querySelector("#active-deliveries");
const deliveryOrderStatus = document.querySelector("#delivery-order-status");

marketTab.addEventListener("click", () => {
    marketTab.classList.add("active");
    marketTab.setAttribute("aria-pressed", "true");
    marketPanel.hidden = false;

    baseTab.classList.remove("active");
    baseTab.setAttribute("aria-pressed", "false");
    basePanel.hidden = true;
    deliveriesTab.classList.remove("active");
    deliveriesTab.setAttribute("aria-pressed", "false");
    deliveriesPanel.hidden = true;

    pageTitle.textContent = "Market price lookup";
    pageIntro.textContent =
        "Check the live exchange price for a material or product.";
});

baseTab.addEventListener("click", () => {
    baseTab.classList.add("active");
    baseTab.setAttribute("aria-pressed", "true");
    basePanel.hidden = false;

    marketTab.classList.remove("active");
    marketTab.setAttribute("aria-pressed", "false");
    marketPanel.hidden = true;
    deliveriesTab.classList.remove("active");
    deliveriesTab.setAttribute("aria-pressed", "false");
    deliveriesPanel.hidden = true;

    pageTitle.textContent = "Base supply overview";
    pageIntro.textContent =
        "Review maintenance resources needed for base operations and feedstock and outputs from current production queues.";
});

deliveriesTab.addEventListener("click", () => {
    deliveriesTab.classList.add("active");
    deliveriesTab.setAttribute("aria-pressed", "true");
    deliveriesPanel.hidden = false;

    marketTab.classList.remove("active");
    marketTab.setAttribute("aria-pressed", "false");
    marketPanel.hidden = true;
    baseTab.classList.remove("active");
    baseTab.setAttribute("aria-pressed", "false");
    basePanel.hidden = true;

    pageTitle.textContent = "Deliveries";
    pageIntro.textContent =
        "Review generated delivery orders and ships currently in transit.";
});

/*
 * The API key and last query remain in JavaScript memory for this page
 * session only. Neither is written to disk or displayed on the page.
 */
let sessionApiKey = "";
let currentQuery = null;
let marketHasResult = false;
let supplyHasResult = false;
let deliveryOrders = [];
let apiPointsUsedThisSession = 0;
let apiPointsTotalKnown = true;


function updateApiKeyUi() {
    const hasKey = Boolean(sessionApiKey);
    marketKeyEntry.hidden = hasKey;
    baseKeyEntry.hidden = hasKey;
    sessionKeyStatus.hidden = !hasKey;
}


function updateApiUsage(data) {
    const usage = data && data.api_usage;
    if (!usage) {
        return;
    }

    if (Number.isInteger(usage.points_used) && usage.points_used >= 0) {
        apiPointsUsedThisSession += usage.points_used;
    } else {
        apiPointsTotalKnown = false;
    }

    const remaining = Number.isInteger(usage.remaining_points)
        ? `${usage.remaining_points} points remaining`
        : "balance unavailable";
    const queryUsage = Number.isInteger(usage.points_used)
        ? `This query used ${usage.points_used} API points.`
        : "This query's point cost is unavailable.";

    apiUsageStatus.textContent =
        `${queryUsage} `
        + `Page session total${apiPointsTotalKnown ? "" : " (known minimum)"}: ${apiPointsUsedThisSession} points. `
        + `Last reported balance (500-point, 10-minute limit): ${remaining}.`;
    apiUsageStatus.hidden = false;
}


function getSessionApiKey(input) {
    if (!sessionApiKey) {
        sessionApiKey = input.value.trim();

        if (!sessionApiKey) {
            input.focus();
            return null;
        }

        updateApiKeyUi();
    }

    input.value = "";
    return sessionApiKey;
}


changeApiKeyButton.addEventListener("click", () => {
    sessionApiKey = "";
    apiPointsUsedThisSession = 0;
    apiPointsTotalKnown = true;
    apiUsageStatus.hidden = true;
    updateApiKeyUi();
    document.querySelector(
        marketPanel.hidden ? "#base-api-key" : "#api-key"
    ).focus();
});


/*
 * Start a completely new commodity/manufacturing query.
 */
form.addEventListener("submit", async (event) => {
    event.preventDefault();

    const apiKey = getSessionApiKey(
        document.querySelector("#api-key")
    );
    if (!apiKey) {
        output.hidden = false;
        output.className = "output error";
        output.textContent = "Enter your Galactic Tycoons API key.";
        return;
    }

    const commodity = document.querySelector("#commodity").value.trim();

    const desiredQuantity = Number.parseInt(
        document.querySelector("#quantity").value,
        10
    );

    /*
     * Create the state for this query.
     *
     * recipeChoices begins empty. As the backend encounters materials
     * with multiple possible recipes, the user's decisions are stored
     * here and sent with every subsequent request.
     */
    currentQuery = {
        commodity,
        desiredQuantity,
        recipeChoices: {},
    };
    marketHasResult = false;
    refreshPriceButton.hidden = true;

    output.hidden = false;
    output.className = "output";
    output.textContent = "Analyzing production requirements...";

    submitButton.disabled = true;

    await continueAnalysis();
});


baseForm.addEventListener("submit", async (event) => {
    event.preventDefault();

    if (!getSessionApiKey(document.querySelector("#base-api-key"))) {
        supplyOutput.hidden = false;
        supplyOutput.className = "output error";
        supplyOutput.textContent =
            "Enter your Limited-access Galactic Tycoons API key.";
        return;
    }

    supplyHasResult = false;
    refreshSupplyButton.hidden = true;
    await loadBaseSupply();
});


refreshPriceButton.addEventListener("click", async () => {
    if (!currentQuery || !sessionApiKey) {
        return;
    }

    refreshPriceButton.disabled = true;
    submitButton.disabled = true;
    output.hidden = false;
    output.className = "output";
    output.textContent = "Refreshing market and production data...";

    try {
        await continueAnalysis();
    } finally {
        refreshPriceButton.disabled = false;
    }
});


refreshSupplyButton.addEventListener("click", async () => {
    if (!sessionApiKey) {
        return;
    }

    refreshSupplyButton.disabled = true;
    baseSubmitButton.disabled = true;

    try {
        await loadBaseSupply();
    } finally {
        refreshSupplyButton.disabled = false;
    }
});


async function loadBaseSupply() {
    supplyOutput.hidden = false;
    supplyOutput.className = "output";
    supplyOutput.textContent = "Loading base production, stock, and consumption...";
    baseSubmitButton.disabled = true;

    try {
        const response = await fetch("/api/base-supply", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
            },
            body: JSON.stringify({
                api_key: sessionApiKey,
            }),
        });

        const data = await response.json();
        updateApiUsage(data);

        if (!response.ok) {
            throw new Error(
                data.error || "The base supply lookup failed."
            );
        }

        if (data.status !== "complete" || !data.summary) {
            throw new Error(
                "The server returned an unexpected response."
            );
        }

        supplyOutput.innerHTML =
            renderSupplySummary(data.summary);
        renderDeliveryLists(data.summary.deliveries);
        supplyHasResult = true;
        refreshSupplyButton.hidden = false;

    } catch (error) {
        supplyOutput.className = "output error";
        supplyOutput.textContent = error.message;

    } finally {
        baseSubmitButton.disabled = false;
        refreshSupplyButton.hidden = !supplyHasResult;
    }
}


supplyOutput.addEventListener("click", async (event) => {
    const button = event.target.closest?.(".create-order-button");
    if (!button) {
        return;
    }

    button.disabled = true;
    deliveryOrderStatus.hidden = false;
    deliveryOrderStatus.className = "delivery-order-status";
    deliveryOrderStatus.textContent = "Checking current warehouse stock...";

    try {
        const response = await fetch("/api/delivery-order", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
            },
            body: JSON.stringify({
                api_key: sessionApiKey,
                base_id: Number(button.dataset.baseId),
                material_id: Number(button.dataset.materialId),
                order_type: button.dataset.orderType || "maintenance",
            }),
        });
        const data = await response.json();
        updateApiUsage(data);

        if (!response.ok) {
            throw new Error(data.error || "The delivery order could not be created.");
        }
        if (data.status !== "complete" || !data.order) {
            throw new Error("The server returned an unexpected response.");
        }

        deliveryOrders.push(data.order);
        renderDeliveryOrders();
        deliveryOrderStatus.textContent =
            `Order created: ${formatQuantity(data.order.quantity)} ${data.order.resource} from ${data.order.source_base} to ${data.order.destination_base}.`;

    } catch (error) {
        deliveryOrderStatus.className = "delivery-order-status error";
        deliveryOrderStatus.textContent = error.message;

    } finally {
        button.disabled = false;
    }
});


deliveryOrdersOutput.addEventListener("click", (event) => {
    const button = event.target.closest?.(".delete-order-button");
    if (!button) {
        return;
    }

    const orderIndex = Number(button.dataset.orderIndex);
    if (
        !Number.isInteger(orderIndex)
        || orderIndex < 0
        || orderIndex >= deliveryOrders.length
    ) {
        return;
    }

    deliveryOrders.splice(orderIndex, 1);
    renderDeliveryOrders();
});


/*
 * Send the current query state to Flask.
 *
 * This function may be called several times for one user query:
 *
 *      initial request
 *          ↓
 *      recipe choice required
 *          ↓
 *      user selects recipe
 *          ↓
 *      same query is resubmitted
 *          ↓
 *      another recipe choice may be required
 *          ↓
 *      eventually status = "complete"
 */
async function continueAnalysis() {
    if (!currentQuery) {
        return;
    }

    output.className = "output";

    try {
        const response = await fetch("/api/price", {
            method: "POST",

            headers: {
                "Content-Type": "application/json",
            },

            body: JSON.stringify({
                commodity: currentQuery.commodity,
                api_key: sessionApiKey,
                desired_quantity: currentQuery.desiredQuantity,
                recipe_choices: currentQuery.recipeChoices,
            }),
        });

        const data = await response.json();
        updateApiUsage(data);

        if (!response.ok) {
            throw new Error(
                data.error || "The price lookup failed."
            );
        }

        /*
         * The backend reached a material with multiple possible recipes.
         *
         * Stop presenting the final result and instead ask the user
         * which recipe should be used.
         */
        if (data.status === "choice_required") {
            renderRecipeChoice(data);
            return;
        }

        /*
         * The backend successfully followed the selected production path
         * all the way to basal/external resources.
         */
        if (data.status === "complete") {
            output.innerHTML = renderResult(data.result);
            marketHasResult = true;
            refreshPriceButton.hidden = false;

            finishQuery();
            return;
        }

        /*
         * Defensive handling in case the backend returns a response
         * structure that this frontend does not recognize.
         */
        throw new Error(
            "The server returned an unexpected response."
        );

    } catch (error) {
        output.className = "output error";
        output.textContent = error.message;

        finishQuery();
    }
}


/*
 * Display a recipe-selection prompt.
 *
 * Only the immediate inputs for each available recipe are shown.
 * The alternatives are NOT recursively decomposed here.
 *
 * Once the user selects one recipe, only that recipe path will be
 * analyzed by the backend.
 */
function renderRecipeChoice(data) {
    const recipes = Array.isArray(data.recipes)
        ? data.recipes
        : [];

    const recipeMarkup = recipes.map(
        (recipe, index) => {

            const inputMarkup =
                Array.isArray(recipe.inputs) &&
                recipe.inputs.length
                    ? `
                        <ul class="choice-inputs">
                            ${recipe.inputs.map(
                                (input) => `
                                    <li>
                                        <strong>${escapeHtml(input.name)}</strong>:
                                        ${formatQuantity(input.amount)}
                                    </li>
                                `
                            ).join("")}
                        </ul>
                    `
                    : `
                        <p>
                            No material inputs.
                        </p>
                    `;

            return `
                <div class="recipe-choice">

                    <h4>
                        Option ${index + 1}:
                        ${escapeHtml(recipe.building)}
                    </h4>

                    ${
                        recipe.recipe_id
                            ? `
                                <p>
                                    Recipe ID:
                                    ${recipe.recipe_id}
                                </p>
                            `
                            : ""
                    }

                    <p>
                        Produces:
                        ${formatQuantity(recipe.output_amount)}
                        unit${recipe.output_amount === 1 ? "" : "s"}
                    </p>

                    <p>
                        Required technology:
                        ${recipe.required_technology}
                    </p>

                    <strong>Inputs</strong>

                    ${inputMarkup}

                    <button
                        type="button"
                        class="recipe-select-button"
                        data-material-id="${data.material_id}"
                        data-recipe-id="${recipe.recipe_id}"
                    >
                        Use ${escapeHtml(recipe.building)}
                    </button>

                </div>
            `;
        }
    ).join("");

    output.innerHTML = `
        <div class="recipe-selection">

            <h2>Recipe choice required</h2>

            <p>
                <strong>${escapeHtml(data.material_name)}</strong>
                can be obtained using more than one recipe.
            </p>

            <p>
                Select the production method available to your company.
                Only the selected path will be analyzed further.
            </p>

            <div class="recipe-options">
                ${recipeMarkup}
            </div>

            <div class="recipe-choice external-choice">

                <h4>None</h4>

                <p>
                    Select this if your company cannot produce
                    ${escapeHtml(data.material_name)}
                    internally.
                </p>

                <p>
                    It will be treated as an externally sourced
                    resource for this query.
                </p>

                <button
                    type="button"
                    class="recipe-none-button"
                    data-material-id="${data.material_id}"
                >
                    None — source externally
                </button>

            </div>

        </div>
    `;

    /*
     * Attach click handlers to the dynamically generated recipe buttons.
     */
    document
        .querySelectorAll(".recipe-select-button")
        .forEach((button) => {

            button.addEventListener(
                "click",
                async () => {

                    const materialId =
                        button.dataset.materialId;

                    const recipeId =
                        button.dataset.recipeId;

                    /*
                     * JSON object keys are strings, which matches what
                     * the Python backend expects.
                     */
                    currentQuery.recipeChoices[
                        materialId
                    ] = recipeId;

                    output.innerHTML =
                        "<p>Continuing analysis...</p>";

                    await continueAnalysis();
                }
            );
        });


    /*
     * Attach the handler for "None".
     *
     * null is sent to Python, where it means:
     * stop decomposing this material and treat it as external.
     */
    const noneButton =
        document.querySelector(
            ".recipe-none-button"
        );

    if (noneButton) {

        noneButton.addEventListener(
            "click",
            async () => {

                const materialId =
                    noneButton.dataset.materialId;

                currentQuery.recipeChoices[
                    materialId
                ] = null;

                output.innerHTML =
                    "<p>Continuing analysis...</p>";

                await continueAnalysis();
            }
        );
    }
}


/*
 * Re-enable starting a new query after the current analysis ends.
 */
function finishQuery() {
    submitButton.disabled = false;
    refreshPriceButton.hidden = !marketHasResult;
}


/*
 * Format a number as US currency.
 */
function formatPrice(value) {

    return new Intl.NumberFormat(
        "en-US",
        {
            style: "currency",
            currency: "USD",
            minimumFractionDigits: 2,
        }
    ).format(value);
}


/*
 * Escape text received from the API before inserting it into HTML.
 */
function escapeHtml(value) {

    return String(value).replace(
        /[&<>'"]/g,
        (character) => ({
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            "'": "&#39;",
            '"': "&quot;",
        }[character])
    );
}


/*
 * Render the completed commodity/manufacturing analysis.
 */
function renderResult(data) {

    const analysis = data.analysis;

    const recipes =
        Array.isArray(analysis.recipes)
            ? analysis.recipes
            : [];

    const recipeMarkup = recipes.length
        ? recipes.map(
            (recipe, index) => `
                <li>

                    <strong>
                        Recipe ${index + 1}
                        ${
                            recipe.recipe_id
                                ? ` (ID ${recipe.recipe_id})`
                                : ""
                        }
                    </strong>

                    <span>
                        Building:
                        ${escapeHtml(recipe.building)}
                    </span>

                    <span>
                        Production batches:
                        ${recipe.production_batches}
                    </span>

                    ${
                        recipe.inputs.length
                            ? renderInputs(recipe.inputs)
                            : "<span>Precursors: None</span>"
                    }

                    <span>
                        Output:
                        ${recipe.output_amount}
                        unit${recipe.output_amount === 1 ? "" : "s"}
                    </span>

                    <span>
                        Required technology:
                        ${recipe.required_technology}
                    </span>

                    ${
                        renderBasalResources(
                            recipe.basal_resources
                        )
                    }

                </li>
            `
        ).join("")
        : `
            <li>
                No internal production recipe was selected.
                This commodity is being treated as externally sourced.
            </li>
        `;

    const facilitiesMarkup =
        renderFacilities(
            analysis.facilities || []
        );

    /*
     * Some results, especially externally sourced top-level materials,
     * store the basal summary directly on analysis rather than inside
     * a recipe.
     */
    const overallBasalMarkup =
        recipes.length === 0
            ? renderBasalResources(
                analysis.basal_resources
            )
            : "";

    return `
        <h2>
            ${escapeHtml(data.commodity)}
        </h2>

        <p class="price">
            ${formatPrice(data.price_per_unit)}
            per unit
        </p>

        <p class="total-price">
            Total for ${data.quantity}:
            ${formatPrice(data.total_price)}
        </p>

        <div class="analysis">

            <p class="origin">
                Origin:
                <strong>
                    ${escapeHtml(analysis.source)}
                </strong>
            </p>

            <h3>
                Selected production path
            </h3>

            <ul>
                ${recipeMarkup}
            </ul>

            ${overallBasalMarkup}

            ${facilitiesMarkup}

        </div>
    `;
}


function renderSupplySummary(summary) {
    const companyMaterials = Array.isArray(summary.materials)
        ? summary.materials
        : [];
    const bases = Array.isArray(summary.bases)
        ? summary.bases
        : [];

    const maintenanceBaseMarkup = bases.length
        ? bases.map(
            (base, index) => {
                const materials = Array.isArray(base.materials)
                    ? base.materials
                    : [];
                const surplusCount = materials.filter(
                    (material) => Number(material.net || 0) > 0
                ).length;
                const deficitCount = materials.filter(
                    (material) => Number(material.net || 0) < 0
                ).length;

                return `
                    <details class="base-card"${index === 0 ? " open" : ""}>
                        <summary>
                            <span>${escapeHtml(base.name)}</span>
                            <span class="base-status">
                                ${surplusCount} surplus | ${deficitCount} deficit
                            </span>
                        </summary>
                        ${renderSupplyTable(materials, base.id)}
                    </details>
                `;
            }
        ).join("")
        : `<p class="empty-summary">No bases were returned for this company.</p>`;

    const productionBaseMarkup = bases.length
        ? bases.map(
            (base, index) => `
                <details class="base-card"${index === 0 ? " open" : ""}>
                    <summary>${escapeHtml(base.name)}</summary>
                    ${renderProductionBreakdown(base.production, base.id)}
                </details>
            `
        ).join("")
        : `<p class="empty-summary">No bases were returned for this company.</p>`;

    return `
        <section class="supply-summary" aria-labelledby="company-maintenance-title">
            <div class="summary-heading">
                <div>
                    <p class="eyebrow">Required for base operations</p>
                    <h2 id="company-maintenance-title">Company-wide maintenance resources</h2>
                </div>
                <span class="rate-badge">Units per day</span>
            </div>
            ${renderSupplyTable(companyMaterials)}
        </section>

        <section class="base-breakdown" aria-labelledby="maintenance-base-title">
            <h2 id="maintenance-base-title">Maintenance resources by base</h2>
            <p class="section-note">
                These materials are needed for each base to operate effectively.
            </p>
            ${maintenanceBaseMarkup}
        </section>

        <section class="production-summary" aria-labelledby="production-title">
            <h2 id="production-title">Production</h2>
            <p class="section-note">
                Maintenance resources are listed above and omitted from Feedstock; final maintenance resources produced
                locally remain in Outputs. Feedstock lists materials consumed but not produced at that scope. Outputs lists
                materials produced but not consumed there. Intermediate and warehouse-only materials are omitted.
            </p>

            <section class="production-scope" aria-labelledby="company-production-title">
                <h3 id="company-production-title">Company-wide</h3>
                ${renderProductionBreakdown(summary.production)}
            </section>

            <section class="production-scope" aria-labelledby="base-production-title">
                <h3 id="base-production-title">By base</h3>
                ${productionBaseMarkup}
            </section>
        </section>
    `;
}


function renderDeliveryOrders() {
    deliveryOrdersOutput.innerHTML = deliveryOrders.length
        ? `
            <div class="delivery-table-wrap">
                <table class="delivery-table">
                    <thead>
                        <tr>
                            <th scope="col">Base needing supply</th>
                            <th scope="col">Resource needed</th>
                            <th scope="col">Quantity</th>
                            <th scope="col">Draw from</th>
                            <th scope="col">Action</th>
                        </tr>
                    </thead>
                    <tbody>
                        ${deliveryOrders.map(
                            (order, index) => `
                                <tr>
                                    <th scope="row">${escapeHtml(order.destination_base)}</th>
                                    <td>${escapeHtml(order.resource)}</td>
                                    <td>${formatQuantity(order.quantity)}</td>
                                    <td>${escapeHtml(order.source_base)}</td>
                                    <td>
                                        <button
                                            type="button"
                                            class="delete-order-button"
                                            data-order-index="${index}"
                                            aria-label="Delete delivery order for ${escapeHtml(order.resource)} to ${escapeHtml(order.destination_base)}"
                                        >
                                            Delete
                                        </button>
                                    </td>
                                </tr>
                            `
                        ).join("")}
                    </tbody>
                </table>
            </div>
        `
        : `<p class="empty-summary">Create orders from the Base Supply tab.</p>`;
}


function renderDeliveryLists(deliveries) {
    renderDeliveryOrders();
    const ships = Array.isArray(deliveries) ? deliveries : [];

    activeDeliveriesOutput.innerHTML = ships.length
        ? `
            <div class="delivery-table-wrap">
                <table class="delivery-table">
                    <thead>
                        <tr>
                            <th scope="col">Ship</th>
                            <th scope="col">Manifest</th>
                            <th scope="col">Destination</th>
                        </tr>
                    </thead>
                    <tbody>
                        ${ships.map(
                            (ship) => {
                                const manifest = Array.isArray(ship.manifest)
                                    ? ship.manifest
                                    : [];
                                const manifestText = manifest.length
                                    ? manifest.map(
                                        (item) => `${escapeHtml(item.name)}: ${formatQuantity(item.quantity)}`
                                    ).join("<br>")
                                    : "Empty";

                                return `
                                    <tr>
                                        <th scope="row">${escapeHtml(ship.name)}</th>
                                        <td>${manifestText}</td>
                                        <td>${escapeHtml(ship.destination)}</td>
                                    </tr>
                                `;
                            }
                        ).join("")}
                    </tbody>
                </table>
            </div>
        `
        : `<p class="empty-summary">No ships are currently in transit.</p>`;
}


function renderProductionBreakdown(production, baseId = null) {
    const feedstock = Array.isArray(production?.feedstock)
        ? production.feedstock
        : [];
    const outputs = Array.isArray(production?.outputs)
        ? production.outputs
        : [];

    return `
        <div class="production-breakdown">
            ${renderProductionCategory(
                "Feedstock",
                feedstock,
                "Consumed per day",
                true,
                baseId
            )}
            ${renderProductionCategory(
                "Outputs",
                outputs,
                "Produced per day"
            )}
        </div>
    `;
}


function renderProductionCategory(
    title,
    materials,
    rateLabel,
    includeStockout = false,
    baseId = null
) {
    const rows = materials.length
        ? materials.map(
            (material) => `
                <tr>
                    <th scope="row">${escapeHtml(material.name)}</th>
                    <td>${formatQuantity(material.rate)}</td>
                    ${
                        includeStockout
                            ? `<td>${renderStockoutTime(material.stockout_days, material.stock_available)}</td>`
                            : ""
                    }
                    ${
                        includeStockout && baseId !== null
                            ? `
                                <td>
                                    <button
                                        type="button"
                                        class="create-order-button"
                                        data-base-id="${baseId}"
                                        data-material-id="${material.id}"
                                        data-order-type="production"
                                        aria-label="Create delivery order for ${escapeHtml(material.name)} to this base"
                                    >
                                        Create Order
                                    </button>
                                </td>
                            `
                            : ""
                    }
                </tr>
            `
        ).join("")
        : `<tr><td class="empty-production" colspan="${includeStockout ? (baseId !== null ? 4 : 3) : 2}">None</td></tr>`;

    return `
        <section class="production-category" aria-label="${title}">
            <h4>${title}</h4>
            <div class="production-table-wrap">
                <table class="production-table">
                    <thead>
                        <tr>
                            <th scope="col">Material</th>
                            <th scope="col">${rateLabel}</th>
                            ${includeStockout ? `<th scope="col">Time to stockout</th>` : ""}
                            ${includeStockout && baseId !== null ? "<th scope=\"col\">Action</th>" : ""}
                        </tr>
                    </thead>
                    <tbody>${rows}</tbody>
                </table>
            </div>
        </section>
    `;
}


function renderSupplyTable(materials, baseId = null) {
    return `
        <div class="supply-table-wrap">
            <table class="supply-table">
                <thead>
                    <tr>
                        <th scope="col">Maintenance resource</th>
                        <th scope="col">Production</th>
                        <th scope="col">Consumption</th>
                        <th scope="col">Net</th>
                        <th scope="col">Time to stockout</th>
                        <th scope="col">Stock / 4-day target</th>
                    </tr>
                </thead>
                <tbody>
                    ${materials.map(
                        (material) => {
                            const net = Number(material.net || 0);
                            const netClass = net > 0
                                ? "net-positive"
                                : net < 0
                                    ? "net-negative"
                                    : "net-neutral";

                            return `
                                <tr>
                                    <th scope="row">
                                        ${escapeHtml(material.name)}
                                    </th>
                                    <td>${formatQuantity(material.production)}</td>
                                    <td>
                                        ${formatQuantity(material.consumption)}
                                        ${
                                            Number(material.workforce_consumption) > 0
                                                ? `
                                                    <span class="rate-breakdown">
                                                        Workers ${formatQuantity(material.workforce_consumption)}
                                                    </span>
                                                `
                                                : ""
                                        }
                                    </td>
                                    <td class="${netClass}">
                                        ${net > 0 ? "+" : ""}${formatQuantity(net)}
                                        ${
                                            net < 0 && baseId !== null
                                                ? `
                                                    <button
                                                        type="button"
                                                        class="create-order-button"
                                                        data-base-id="${baseId}"
                                                        data-material-id="${material.id}"
                                                        aria-label="Create delivery order for ${escapeHtml(material.name)} to this base"
                                                    >
                                                        Create Order
                                                    </button>
                                                `
                                                : ""
                                        }
                                    </td>
                                    <td>${renderStockoutTime(material.stockout_days, material.stock_available)}</td>
                                    <td>
                                        ${
                                            material.stock_available
                                                ? `
                                                    <span class="stock-target-details">
                                                        <span>Current incl. inbound: ${formatQuantity(material.stock)}</span>
                                                        ${
                                                            Number(material.in_transit_stock) > 0
                                                                ? `<span>In transit: ${formatQuantity(material.in_transit_stock)}</span>`
                                                                : ""
                                                        }
                                                        <span>4-day target: ${formatQuantity(material.four_day_stock_target)}</span>
                                                        <span>Additional needed: ${formatQuantity(material.additional_stock_needed)}</span>
                                                    </span>
                                                `
                                                : "Stock data unavailable"
                                        }
                                    </td>
                                </tr>
                            `;
                        }
                    ).join("")}
                </tbody>
            </table>
        </div>
    `;
}


/*
 * Format material quantities without unnecessary decimal places.
 */
function formatQuantity(value) {

    const number = Number(value);

    if (!Number.isFinite(number)) {
        return "0";
    }

    return Number.isInteger(number)
        ? number.toString()
        : number.toFixed(2);
}


function formatTimeToStockout(days, stockAvailable) {
    if (!stockAvailable) {
        return "Stock data unavailable";
    }

    if (days === null || days === undefined) {
        return "No projected stockout";
    }

    const number = Number(days);
    if (!Number.isFinite(number) || number < 0) {
        return "Unavailable";
    }

    if (number === 0) {
        return "Now";
    }

    if (number >= 1) {
        return `${formatQuantity(number)} days`;
    }

    const hours = number * 24;
    if (hours >= 1) {
        return `${formatQuantity(hours)} hours`;
    }

    return `${Math.max(1, Math.floor(number * 24 * 60))} min`;
}


function isStockoutWithinFourDays(days, stockAvailable) {
    if (!stockAvailable || days === null || days === undefined) {
        return false;
    }

    const number = Number(days);
    return Number.isFinite(number) && number >= 0 && number < 4;
}


function renderStockoutTime(days, stockAvailable) {
    const warningClass = isStockoutWithinFourDays(days, stockAvailable)
        ? "stockout-warning"
        : "";

    return `<span class="${warningClass}">${formatTimeToStockout(days, stockAvailable)}</span>`;
}


/*
 * Display direct recipe inputs.
 */
function renderInputs(inputs) {

    return `
        <ul class="recipe-inputs">

            ${inputs.map(
                (item) => `
                    <li>

                        <span>
                            <strong>
                                ${escapeHtml(item.name)}
                            </strong>:

                            ${
                                formatQuantity(
                                    item.per_unit ??
                                    item.amount
                                )
                            }
                            per unit,

                            ${
                                formatQuantity(
                                    item.total ??
                                    item.amount
                                )
                            }
                            total
                        </span>

                        ${
                            renderNestedRecipes(
                                item.recipes || []
                            )
                        }

                    </li>
                `
            ).join("")}

        </ul>
    `;
}


/*
 * Display only the recipe path actually selected by the user.
 *
 * The updated backend no longer sends all alternative branches.
 */
function renderNestedRecipes(recipes) {

    if (!recipes.length) {
        return "";
    }

    return `
        <ul class="nested-recipes">

            ${recipes.map(
                (recipe) => `

                    <li>

                        <strong>
                            Use ${escapeHtml(recipe.building)}
                        </strong>

                        ${
                            recipe.recipe_id
                                ? ` (Recipe ${recipe.recipe_id})`
                                : ""
                        }

                        <span>
                            Produces
                            ${formatQuantity(recipe.output_amount)}
                            unit${recipe.output_amount === 1 ? "" : "s"};

                            required technology:
                            ${recipe.required_technology}
                        </span>

                        ${
                            recipe.inputs.length
                                ? renderInputs(recipe.inputs)
                                : `
                                    <span>
                                        Basal resource:
                                        no further inputs.
                                    </span>
                                `
                        }

                    </li>

                `
            ).join("")}

        </ul>
    `;
}


/*
 * Display the final flattened list of basal resources and materials
 * that the user elected to source externally.
 */
function renderBasalResources(summary) {

    if (
        !summary ||
        !Array.isArray(summary.resources) ||
        summary.resources.length === 0
    ) {
        return `
            <span class="basal-summary">
                Basal/external resources: None
            </span>
        `;
    }

    const resources =
        summary.resources.map(
            (resource) => {

                let classificationLabel =
                    "Basal resource";

                if (
                    resource.classification ===
                    "external"
                ) {
                    classificationLabel =
                        "Externally sourced";
                }

                return `
                    <li>

                        <strong>
                            ${escapeHtml(resource.name)}
                        </strong>

                        <span>
                            Type:
                            ${escapeHtml(
                                classificationLabel
                            )}
                        </span>

                        <span>
                            Quantity:
                            ${
                                formatQuantity(
                                    resource.quantity
                                )
                            }
                        </span>

                        <span>
                            Unit price:
                            ${
                                resource.unit_price === null
                                    ? "Unavailable"
                                    : formatPrice(
                                        resource.unit_price
                                    )
                            }
                        </span>

                        <span>
                            Total price:
                            ${
                                resource.total_price === null
                                    ? "Unavailable"
                                    : formatPrice(
                                        resource.total_price
                                    )
                            }
                        </span>

                    </li>
                `;
            }
        ).join("");

    return `
        <div class="basal-summary">

            <strong>
                Basal and externally sourced resources
            </strong>

            <ul>
                ${resources}
            </ul>

            <p class="grand-total">
                Grand total:
                ${formatPrice(summary.grand_total)}
            </p>

        </div>
    `;
}


/*
 * Display the production/extraction facilities actually needed
 * along the selected recipe path.
 */
function renderFacilities(facilities) {

    if (
        !Array.isArray(facilities) ||
        facilities.length === 0
    ) {
        return "";
    }

    return `
        <div class="facility-summary">

            <h3>
                Required facilities
            </h3>

            <ul>
                ${facilities.map(
                    (facility) => `
                        <li>
                            ${escapeHtml(facility)}
                        </li>
                    `
                ).join("")}
            </ul>

        </div>
    `;
}