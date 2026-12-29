/* =====================================================================
 * rig-detail.js — Rig detail page interactions
 * =====================================================================
 *
 * Phase 0.4 JS extraction: handles the page-level UI interactions
 * for the rig detail view (base template: dashboard/rig_detail.html).
 * These were previously inline at the bottom of rig_detail.html.
 *
 * Responsibilities:
 *   - Tab switching (Metrics / Charts / Containers / Errors / Report)
 *   - Report range selection (24h / 7d / 30d)
 *   - Inline rename form toggle
 *   - Delete confirmation modal (show/hide, Esc to close, click outside)
 *   - Lazy-load charts when Charts tab is first opened
 *   - Lazy-load report data when Report tab is first opened
 *
 * Depends on:
 *   - htmx (loaded via CDN in base.html)
 *   - window.GRM.ChartRuntime (for chart loading)
 *   - window.GRM.RigState (set by the page, e.g. { rigUuid: '...' })
 *
 * Exposes (via window.RD = window.RD || ...):
 *   - switchTab, selectReportRange, toggleRenameForm,
 *     showDeleteModal, hideDeleteModal, setChartRange
 *
 * The function names are kept short and global so the inline
 * `onclick="..."` attributes in the template don't need to change.
 * ===================================================================== */

(function () {
    'use strict';

    var Runtime = window.GRM.ChartRuntime;

    // ---------------------------------------------------------------
    // Tab switching
    // ---------------------------------------------------------------

    function switchTab(tabName) {

        // Hide all tab contents.
        document.querySelectorAll('.tab-content').forEach(function (el) {
            el.classList.add('hidden');
        });

        // Reset navigation buttons.
        document.querySelectorAll('.tab-btn').forEach(function (el) {
            el.classList.remove(
                'bg-blue-600',
                'hover:bg-blue-700',
                'text-white'
            );

            el.classList.add(
                'bg-gray-800',
                'text-gray-300',
                'hover:bg-gray-700',
                'hover:text-white'
            );
        });

        // Display selected tab.
        var content = document.getElementById(
            'tab-content-' + tabName
        );

        if (content) {
            content.classList.remove('hidden');
        }

        // Highlight selected navigation button.
        var btn = document.getElementById(
            'tab-' + tabName
        );

        if (btn) {
            btn.classList.remove(
                'bg-gray-800',
                'text-gray-300',
                'hover:bg-gray-700',
                'hover:text-white'
            );

            btn.classList.add(
                'bg-blue-600',
                'hover:bg-blue-700',
                'text-white'
            );
        }

        // Show range controls for Charts and Report tabs, switching the group.
        var timeframe = document.getElementById(
            'chart-timeframe'
        );

        if (timeframe) {
            timeframe.classList.toggle(
                'hidden',
                tabName !== 'charts' && tabName !== 'report'
            );

            var chartGroup = document.getElementById(
                'chart-range-group'
            );
            var reportGroup = document.getElementById(
                'report-range-group'
            );

            if (chartGroup) {
                chartGroup.classList.toggle(
                    'hidden',
                    tabName !== 'charts'
                );
            }

            if (reportGroup) {
                reportGroup.classList.toggle(
                    'hidden',
                    tabName !== 'report'
                );
            }
        }

        // Initialize charts only once, after their container becomes visible.
        if (tabName === 'charts') {

            requestAnimationFrame(function () {

                var runtime = window.GRM.ChartRuntime;

                if (!runtime.chartsLoaded && !runtime.isLoading) {

                    runtime.loadCharts(
                        window.GRM.RigState.rigUuid
                    );

                } else if (runtime.chartsLoaded) {

                    // Recalculate chart dimensions after tab visibility changes.
                    runtime.resizeAll();

                }

            });
        }

        // Lazy-load report data.
        if (tabName === 'report') {

            var activeReportBtn = document.querySelector(
                '.report-range-btn.bg-blue-600'
            );
            var reportHours = activeReportBtn
                ? parseInt(activeReportBtn.id.replace('report-range-', ''), 10)
                : 24;
            selectReportRange(reportHours);

            if (!window.GRM.RigState.reportLoaded) {

                window.GRM.RigState.reportLoaded = true;

                htmx.ajax(
                    'GET',
                    window.GRM.RigState.reportUrl,
                    '#report-table-container'
                );
            }
        }
    }

    // ---------------------------------------------------------------
    // Report range selection
    // ---------------------------------------------------------------
    function selectReportRange(hours) {
        var ranges = [24, 168, 720];
        for (var i = 0; i < ranges.length; i++) {
            var btn = document.getElementById('report-range-' + ranges[i]);
            if (!btn) continue;
            if (ranges[i] === hours) {
                btn.classList.remove('bg-gray-700', 'hover:bg-gray-600');
                btn.classList.add('bg-blue-600', 'hover:bg-blue-700');
            } else {
                btn.classList.remove('bg-blue-600', 'hover:bg-blue-700');
                btn.classList.add('bg-gray-700', 'hover:bg-gray-600');
            }
        }
    }

    // ---------------------------------------------------------------
    // Inline rename form
    // ---------------------------------------------------------------
    function toggleRenameForm() {
        var form = document.getElementById('rig-rename-form');
        var text = document.getElementById('rig-name-text');
        var btn = document.getElementById('rig-rename-btn');
        if (form.classList.contains('hidden')) {
            form.classList.remove('hidden');
            text.classList.add('opacity-50');
            btn.classList.add('hidden');
            form.querySelector('input').focus();
        } else {
            form.classList.add('hidden');
            text.classList.remove('opacity-50');
            btn.classList.remove('hidden');
        }
    }

    // After HTMX swaps the rig name back, hide the form.
    // The user submits a rename, HTMX swaps the name span with the
    // updated one, and we close the form.
    document.body.addEventListener('htmx:afterSettle', function (evt) {
        if (evt.detail.target && evt.detail.target.id === 'rig-name-text') {
            var form = document.getElementById('rig-rename-form');
            if (form && !form.classList.contains('hidden')) {
                toggleRenameForm();
            }
        }
    });

    // ---------------------------------------------------------------
    // Delete confirmation modal
    // ---------------------------------------------------------------
    function showDeleteModal() {
        var modal = document.getElementById('delete-modal');
        modal.classList.remove('hidden');
        modal.classList.add('flex');
        document.addEventListener('keydown', deleteModalEscHandler);
    }

    function hideDeleteModal() {
        var modal = document.getElementById('delete-modal');
        modal.classList.add('hidden');
        modal.classList.remove('flex');
        document.removeEventListener('keydown', deleteModalEscHandler);
    }

    function deleteModalEscHandler(evt) {
        if (evt.key === 'Escape') {
            hideDeleteModal();
        }
    }

    // Close modal when clicking outside (on the backdrop, not the
    // modal content). Set up at DOMContentLoaded to ensure the modal
    // element exists in the DOM by then.
    document.addEventListener('DOMContentLoaded', function () {
        var modal = document.getElementById('delete-modal');
        if (modal) {
            modal.addEventListener('click', function (evt) {
                if (evt.target === this) {
                    hideDeleteModal();
                }
            });
        }
    });

    // Chart range button wrapper. Calls the runtime with the new range.
    // Kept as a thin wrapper so the inline onclick="setChartRange(...)"
    // attributes in the template don't need to change.
    function setChartRange(rangeHours) {

        if (Runtime && Runtime.setChartRange) {
            return Runtime.setChartRange(rangeHours);
        }

        console.error(
            'ChartRuntime not loaded — setChartRange not available.'
        );

        return Promise.resolve({
            status: 'error'
        });
    }

    // Public API. Names are kept short to match the existing inline
    // onclick handlers in rig_detail.html (which we don't need to
    // change because we leave the attribute syntax as-is — the global
    // function name is the same).
    window.RD = {
        switchTab: switchTab,
        selectReportRange: selectReportRange,
        toggleRenameForm: toggleRenameForm,
        showDeleteModal: showDeleteModal,
        hideDeleteModal: hideDeleteModal,
        setChartRange: setChartRange,
    };
    // Also expose the functions directly on window for the inline
    // onclick="..." attributes to find them. The same references,
    // just two paths.
    window.switchTab = switchTab;
    window.selectReportRange = selectReportRange;
    window.toggleRenameForm = toggleRenameForm;
    window.showDeleteModal = showDeleteModal;
    window.hideDeleteModal = hideDeleteModal;
    window.setChartRange = setChartRange;
})();
