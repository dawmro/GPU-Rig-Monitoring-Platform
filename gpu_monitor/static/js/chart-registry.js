/* ============================================================
 * chart-registry.js
 *
 * Single source of truth for all historical charts.
 * ============================================================ */

(function () {
    'use strict';

    var Loaders = window.GRM.ChartLoaders;

    if (!Loaders) {
        throw new Error(gettext('ChartLoaders is not initialized.'));
    }

    var registry = [

        // ------------------------------------------------------
        // GPU charts (13)
        // ------------------------------------------------------

        {
            id: 'chartGpuTemp',
            loader: function (uuid, range, options) {
                return Loaders.loadChartMultiGpu(
                    'chartGpuTemp', 'gpu_temp_c',
                    uuid, range, '°C', options
                );
            }
        },

        {
            id: 'chartGpuFan',
            loader: function (uuid, range, options) {
                return Loaders.loadChartMultiGpu(
                    'chartGpuFan', 'gpu_fan_pct',
                    uuid, range, '%', options
                );
            }
        },

        {
            id: 'chartGpuUtil',
            loader: function (uuid, range, options) {
                return Loaders.loadChartMultiGpu(
                    'chartGpuUtil', 'gpu_util_pct',
                    uuid, range, '%', options
                );
            }
        },

        {
            id: 'chartGpuMemCtrlUtil',
            loader: function (uuid, range, options) {
                return Loaders.loadChartMultiGpu(
                    'chartGpuMemCtrlUtil', 'gpu_mem_controller_util_pct',
                    uuid, range, '%', options
                );
            }
        },

        {
            id: 'chartGpuPower',
            loader: function (uuid, range, options) {
                return Loaders.loadChartMultiGpu(
                    'chartGpuPower', 'gpu_power_w',
                    uuid, range, 'W', options
                );
            }
        },

        {
            id: 'chartGpuMem',
            loader: function (uuid, range, options) {
                return Loaders.loadChartMultiGpu(
                    'chartGpuMem', 'gpu_mem_used_mb',
                    uuid, range, ' MB', options
                );
            }
        },

        {
            id: 'chartGpuCoreClock',
            loader: function (uuid, range, options) {
                return Loaders.loadChartMultiGpu(
                    'chartGpuCoreClock', 'gpu_core_clock_mhz',
                    uuid, range, ' ' + gettext('MHz'), options
                );
            }
        },

        {
            id: 'chartGpuMemClock',
            loader: function (uuid, range, options) {
                return Loaders.loadChartMultiGpu(
                    'chartGpuMemClock', 'gpu_mem_clock_mhz',
                    uuid, range, ' ' + gettext('MHz'), options
                );
            }
        },

        {
            id: 'chartGpuTxThroughput',
            loader: function (uuid, range, options) {
                return Loaders.loadChartMultiGpu(
                    'chartGpuTxThroughput', 'gpu_tx_throughput',
                    uuid, range, ' KB/s', options
                );
            }
        },

        {
            id: 'chartGpuRxThroughput',
            loader: function (uuid, range, options) {
                return Loaders.loadChartMultiGpu(
                    'chartGpuRxThroughput', 'gpu_rx_throughput',
                    uuid, range, ' KB/s', options
                );
            }
        },

        {
            id: 'chartGpuVramSat',
            loader: function (uuid, range, options) {
                return Loaders.loadChartMultiGpu(
                    'chartGpuVramSat', 'vram_bandwidth_saturation',
                    uuid, range, '', options
                );
            }
        },

        {
            id: 'chartGpuCoolingEfficiency',
            loader: function (uuid, range, options) {
                return Loaders.loadChartMultiGpu(
                    'chartGpuCoolingEfficiency', 'cooling_efficiency_index',
                    uuid, range, '°C/W', options
                );
            }
        },

        {
            id: 'chartGpuFanAdjustedCooling',
            loader: function (uuid, range, options) {
                return Loaders.loadChartMultiGpu(
                    'chartGpuFanAdjustedCooling', 'fan_adjusted_cooling_response',
                    uuid, range, '°C/W', options
                );
            }
        },

        // ------------------------------------------------------
        // CPU charts (8)
        // ------------------------------------------------------

        {
            id: 'chartCpuUtil',
            loader: function (uuid, range, options) {
                return Loaders.loadChart(
                    'chartCpuUtil', 'cpu_utilization_pct',
                    uuid, range, '%',
                    'rgba(16, 185, 129, 0.8)',
                    'rgba(16, 185, 129, 0.15)',
                    'line', options
                );
            }
        },

        {
            id: 'chartCpuUtilPerCore',
            loader: function (uuid, range, options) {
                // CPU utilization per core
                return Loaders.loadChartMultiCore(
                    'chartCpuUtilPerCore',
                    'cpu_utilization_per_core_pct',
                    uuid, range, '%', options
                );
            }
        },

        {
            id: 'chartCpuTemp',
            loader: function (uuid, range, options) {
                return Loaders.loadChart(
                    'chartCpuTemp', 'cpu_temp_c',
                    uuid, range, '°C',
                    'rgba(245, 158, 11, 0.8)',
                    'rgba(245, 158, 11, 0.15)',
                    'line', options
                );
            }
        },

        {
            id: 'chartCpuTempPerCore',
            loader: function (uuid, range, options) {
                // CPU temperature per core
                return Loaders.loadChartMultiCore(
                    'chartCpuTempPerCore',
                    'cpu_temp_per_core_c',
                    uuid, range, '°C', options
                );
            }
        },

        {
            id: 'chartCpuFreq',
            loader: function (uuid, range, options) {
                return Loaders.loadChart(
                    'chartCpuFreq', 'cpu_freq_current_mhz',
                    uuid, range, ' ' + gettext('MHz'),
                    'rgba(59, 130, 246, 0.8)',
                    'rgba(59, 130, 246, 0.15)',
                    'line', options
                );
            }
        },

        {
            id: 'chartCpuFreqPerCore',
            loader: function (uuid, range, options) {
                // CPU frequency per core
                return Loaders.loadChartMultiCore(
                    'chartCpuFreqPerCore',
                    'cpu_freq_per_core_current_mhz',
                    uuid, range, ' ' + gettext('MHz'), options
                );
            }
        },

        {
            id: 'chartCpuPower',
            loader: function (uuid, range, options) {
                return Loaders.loadChart(
                    'chartCpuPower', 'cpu_power_w',
                    uuid, range, 'W',
                    'rgba(168, 85, 247, 0.8)',
                    'rgba(168, 85, 247, 0.15)',
                    'line', options
                );
            }
        },

        {
            id: 'chartCpuLoad',
            loader: function (uuid, range, options) {
                return Loaders.loadChartLoadAvg(
                    'chartCpuLoad', uuid, range, options
                );
            }
        },

        // ------------------------------------------------------
        // Disk charts (4)
        // ------------------------------------------------------

        {
            id: 'chartDiskUsage',
            loader: function (uuid, range, options) {
                return Loaders.loadChartMultiKey(
                    'chartDiskUsage', 'disk_usage_pct',
                    uuid, range, '%', 'multi_disk', options
                );
            }
        },

        {
            id: 'chartDiskReadWriteThroughput',
            loader: function (uuid, range, options) {
                return Loaders.loadChartMultiKeyDual(
                    'chartDiskReadWriteThroughput',
                    'disk_read_bytes_delta',
                    'disk_write_bytes_delta',
                    uuid, range, ' MB', 'multi_disk',
                    'rgba(59, 130, 246, 0.8)',
                    'rgba(16, 185, 129, 0.8)',
                    options
                );
            }
        },

        {
            id: 'chartDiskReadWriteIops',
            loader: function (uuid, range, options) {
                return Loaders.loadChartMultiKeyDual(
                    'chartDiskReadWriteIops',
                    'disk_read_iops_delta',
                    'disk_write_iops_delta',
                    uuid, range, ' ' + gettext('IOPS'), 'multi_disk',
                    'rgba(59, 130, 246, 0.8)',
                    'rgba(16, 185, 129, 0.8)',
                    options
                );
            }
        },

        {
            id: 'chartDiskUtilization',
            loader: function (uuid, range, options) {
                return Loaders.loadChartMultiKey(
                    'chartDiskUtilization', 'disk_utilization_pct',
                    uuid, range, '%', 'multi_disk', options
                );
            }
        },

        // ------------------------------------------------------
        // System charts (7)
        // ------------------------------------------------------

        {
            id: 'chartTotalPower',
            loader: function (uuid, range, options) {
                return Loaders.loadChart(
                    'chartTotalPower', 'total_system_power_w',
                    uuid, range, 'W',
                    'rgba(59, 130, 246, 0.8)',
                    'rgba(59, 130, 246, 0.15)',
                    'line', options
                );
            }
        },

        {
            id: 'chartCpuGpuPowerRatio',
            loader: function (uuid, range, options) {
                return Loaders.loadChart(
                    'chartCpuGpuPowerRatio', 'cpu_to_gpu_power_ratio',
                    uuid, range, '',
                    'rgba(236, 72, 153, 0.8)',
                    'rgba(236, 72, 153, 0.15)',
                    'line', options
                );
            }
        },

        {
            id: 'chartMemSwap',
            loader: function (uuid, range, options) {
                return Loaders.loadChartMemSwap(
                    'chartMemSwap', uuid, range, options
                );
            }
        },

        {
            id: 'chartNetCombined',
            loader: function (uuid, range, options) {
                return Loaders.loadChartNetworkCombined(
                    'chartNetCombined', uuid, range, options
                );
            }
        },

        {
            id: 'chartUptime',
            loader: function (uuid, range, options) {
                return Loaders.loadChart(
                    'chartUptime', 'uptime_s',
                    uuid, range, ' ' + gettext('days'),
                    'rgba(168, 85, 247, 0.8)',
                    'rgba(168, 85, 247, 0.15)',
                    'line', options
                );
            }
        },

        {
            id: 'chartErrorFreq',
            loader: function (uuid, range, options) {
                return Loaders.loadChart(
                    'chartErrorFreq', 'error_frequency',
                    uuid, range, ' errors/min',
                    'rgba(239, 68, 68, 0.8)',
                    'rgba(239, 68, 68, 0.15)',
                    'bar', options
                );
            }
        },

        {
            id: 'chartActiveJob',
            loader: function (uuid, range, options) {
                return Loaders.loadChart(
                    'chartActiveJob', 'has_active_job',
                    uuid, range, '',
                    'rgba(255, 215, 0, 0.8)',
                    'rgba(255, 215, 0, 0.15)',
                    'line', options
                );
            }
        }

    ];

    // ----------------------------------------------------------
    // Public API
    // ----------------------------------------------------------

    window.GRM = window.GRM || {};

    window.GRM.ChartLoaders.registry = registry;

})();
