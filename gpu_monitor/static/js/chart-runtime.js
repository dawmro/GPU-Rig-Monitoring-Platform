/* ============================================================
 * chart-runtime.js
 *
 * Central chart orchestration and lifecycle.
 * ============================================================ */

(function () {
    'use strict';

    var Base = window.GRM.ChartBase;
    var Loaders = window.GRM.ChartLoaders;

    if (!Base || !Loaders || !Loaders.registry) {
        throw new Error(
            gettext('Chart dependencies are not initialized.')
        );
    }

    var MAX_CONCURRENT_LOADERS = 2;

    var ALLOWED_RANGES = [24, 168, 720];

    var state = {
        instances: {},

        rangeHours: 24,

        chartsLoaded: false,
        isLoading: false,

        generation: 0,

        controller: null,

        lastSummary: null
    };

    // ----------------------------------------------------------
    // Helpers
    // ----------------------------------------------------------

    function labelForRange(hours) {
        var labels = {
            24: '24h',
            168: '7d',
            720: '30d'
        };

        return labels[hours] || null;
    }

    function isValidRange(hours) {
        return ALLOWED_RANGES.indexOf(hours) !== -1;
    }

    function updateRangeButtons(hours) {
        document.querySelectorAll('.chart-range-btn')
            .forEach(function (button) {

                button.classList.remove(
                    'bg-blue-600',
                    'hover:bg-blue-700'
                );

                button.classList.add(
                    'bg-gray-700',
                    'hover:bg-gray-600',
                    'text-white'
                );
            });

        var activeButton = document.getElementById(
            'btn-range-' + labelForRange(hours)
        );

        if (activeButton) {
            activeButton.classList.remove(
                'bg-gray-700',
                'hover:bg-gray-600'
            );

            activeButton.classList.add(
                'bg-blue-600',
                'hover:bg-blue-700',
                'text-white'
            );
        }
    }

    function updateTimeframeLabels(hours) {
        var label = labelForRange(hours);

        document.querySelectorAll('.chart-timeframe-label')
            .forEach(function (element) {
                element.textContent = label;
            });
    }

    function updateLoadSummary(message) {
        var element = document.getElementById('chart-load-status');

        if (element) {
            element.textContent = message;
        }
    }

    function destroyAll() {
        Object.keys(state.instances).forEach(function (canvasId) {
            Base.safeDestroy(canvasId, state.instances);
        });
    }

    function resizeAll() {
        Object.keys(state.instances).forEach(function (canvasId) {
            var chart = state.instances[canvasId];

            if (chart) {
                chart.resize();
            }
        });
    }

    // ----------------------------------------------------------
    // Cancel previous loading cycle
    // ----------------------------------------------------------

    function cancelLoading() {

        if (state.controller) {
            state.controller.abort();
            state.controller = null;
        }

        state.isLoading = false;
    }

    // ----------------------------------------------------------
    // Main chart loading function
    // ----------------------------------------------------------

    function loadCharts(uuid) {

        uuid = uuid || (
            window.GRM.RigState &&
            window.GRM.RigState.rigUuid
        );

        if (!uuid) {
            console.error(gettext('Cannot load charts: missing rig UUID.'));

            return Promise.resolve({
                status: 'error'
            });
        }

        // Cancel requests from previous range selections.
        cancelLoading();

        var generation = ++state.generation;

        var controller = new AbortController();

        state.controller = controller;

        state.chartsLoaded = false;
        state.isLoading = true;

        state.lastSummary = null;

        var signal = controller.signal;

        var entries = Loaders.registry;

        var total = entries.length;

        // Remove old chart instances before starting the new cycle.
        destroyAll();

        // Display loading state for all chart cards.
        entries.forEach(function (entry) {
            Base.setStatus(
                entry.id,
                'loading',
                gettext('Loading chart data...')
            );
        });

        updateLoadSummary(
            interpolate(ngettext('Loading %s chart...', 'Loading %s charts...', total), [total], false)
        );

        var stats = {
            success: 0,
            empty: 0,
            error: 0,
            skipped: 0,
            aborted: 0
        };

        var nextIndex = 0;

        // One worker loads one chart at a time.
        function worker() {

            if (generation !== state.generation || signal.aborted) {
                return Promise.resolve();
            }

            if (nextIndex >= entries.length) {
                return Promise.resolve();
            }

            var entry = entries[nextIndex++];

            var context = {
                signal: signal,

                isCurrent: function () {
                    return (
                        generation === state.generation &&
                        !signal.aborted
                    );
                }
            };

            return Promise.resolve()

                .then(function () {
                    return entry.loader(
                        uuid,
                        state.rangeHours,
                        context
                    );
                })

                .then(function (result) {
                    if (generation !== state.generation) {
                        return;
                    }

                    var status = result && result.status
                        ? result.status
                        : 'error';

                    if (stats[status] !== undefined) {
                        stats[status]++;
                    }

                })

                .catch(function (error) {

                    if (generation !== state.generation ||
                        error.name === 'AbortError') {
                        return;
                    }

                    console.error(
                        gettext('Unexpected chart loader failure:'),
                        entry.id,
                        error
                    );

                    stats.error++;

                    Base.setStatus(
                        entry.id,
                        'error',
                        gettext('Unable to load chart data.')
                    );
                })

                .then(worker);
        }

        // Start a limited number of workers.
        var workerCount = Math.min(
            MAX_CONCURRENT_LOADERS,
            entries.length
        );

        var workers = [];

        for (var i = 0; i < workerCount; i++) {
            workers.push(worker());
        }

        return Promise.all(workers).then(function () {

            // An older loading cycle must never update current state.
            if (generation !== state.generation) {
                return {
                    status: 'aborted'
                };
            }

            state.chartsLoaded = true;
            state.isLoading = false;

            state.controller = null;

            state.lastSummary = stats;

            var summary = interpolate(
                ngettext(
                    '%s chart loaded · %s without data · %s failed',
                    '%s charts loaded · %s without data · %s failed',
                    stats.success
                ),
                [stats.success, stats.empty, stats.error],
                false
            );

            updateLoadSummary(summary);

            return {
                status: 'complete',
                stats: stats
            };
        });
    }

    // ----------------------------------------------------------
    // Change chart range
    // ----------------------------------------------------------

    function setChartRange(rangeHours) {

        rangeHours = Number(rangeHours);

        if (!isValidRange(rangeHours)) {
            console.error(
                gettext('Unsupported chart range:'),
                rangeHours
            );

            return Promise.resolve({
                status: 'invalid_range'
            });
        }

        state.rangeHours = rangeHours;

        updateRangeButtons(rangeHours);

        updateTimeframeLabels(rangeHours);

        var uuid = window.GRM.RigState &&
            window.GRM.RigState.rigUuid;

        if (!uuid) {
            return Promise.resolve({
                status: 'error'
            });
        }

        return loadCharts(uuid);
    }

    // ----------------------------------------------------------
    // Public API
    // ----------------------------------------------------------

    window.GRM = window.GRM || {};

    window.GRM.ChartRuntime = {

        get instances() {
            return state.instances;
        },

        get rangeHours() {
            return state.rangeHours;
        },

        get chartsLoaded() {
            return state.chartsLoaded;
        },
        
        get isLoading() {
            return state.isLoading;
        },

        get lastSummary() {
            return state.lastSummary;
        },

        loadCharts: loadCharts,

        setChartRange: setChartRange,

        destroyAll: destroyAll,

        resizeAll: resizeAll,

        cancelLoading: cancelLoading,

        labelForRange: labelForRange
    };

})();
