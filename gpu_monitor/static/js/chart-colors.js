/* ============================================================
 * chart-colors.js
 *
 * Centralized Chart.js color palettes.
 * ============================================================ */

(function () {
    'use strict';

    var GPU_COLORS = [
        { border: 'rgba(59, 130, 246, 0.9)', bg: 'rgba(59, 130, 246, 0.15)' },
        { border: 'rgba(16, 185, 129, 0.9)', bg: 'rgba(16, 185, 129, 0.15)' },
        { border: 'rgba(245, 158, 11, 0.9)', bg: 'rgba(245, 158, 11, 0.15)' },
        { border: 'rgba(239, 68, 68, 0.9)', bg: 'rgba(239, 68, 68, 0.15)' },
        { border: 'rgba(168, 85, 247, 0.9)', bg: 'rgba(168, 85, 247, 0.15)' },
        { border: 'rgba(14, 165, 233, 0.9)', bg: 'rgba(14, 165, 233, 0.15)' },
        { border: 'rgba(236, 72, 153, 0.9)', bg: 'rgba(236, 72, 153, 0.15)' },
        { border: 'rgba(251, 146, 60, 0.9)', bg: 'rgba(251, 146, 60, 0.15)' },
        { border: 'rgba(20, 184, 166, 0.9)', bg: 'rgba(20, 184, 166, 0.15)' },
        { border: 'rgba(139, 92, 246, 0.9)', bg: 'rgba(139, 92, 246, 0.15)' },
        { border: 'rgba(244, 114, 182, 0.9)', bg: 'rgba(244, 114, 182, 0.15)' },
        { border: 'rgba(250, 204, 21, 0.9)', bg: 'rgba(250, 204, 21, 0.15)' },
        { border: 'rgba(45, 212, 191, 0.9)', bg: 'rgba(45, 212, 191, 0.15)' },
        { border: 'rgba(124, 58, 237, 0.9)', bg: 'rgba(124, 58, 237, 0.15)' },
        { border: 'rgba(217, 70, 239, 0.9)', bg: 'rgba(217, 70, 239, 0.15)' },
        { border: 'rgba(8, 145, 178, 0.9)', bg: 'rgba(8, 145, 178, 0.15)' }
    ];

    var LOADAVG = [
        { border: 'rgba(16, 185, 129, 0.9)', bg: 'rgba(16, 185, 129, 0.15)' },
        { border: 'rgba(245, 158, 11, 0.9)', bg: 'rgba(245, 158, 11, 0.15)' },
        { border: 'rgba(239, 68, 68, 0.9)', bg: 'rgba(239, 68, 68, 0.15)' }
    ];

    var MEM = [
        { border: 'rgba(14, 165, 233, 0.9)', bg: 'rgba(14, 165, 233, 0.15)' },
        { border: 'rgba(34, 197, 94, 0.9)', bg: 'rgba(34, 197, 94, 0.10)' },
        { border: 'rgba(239, 68, 68, 0.9)', bg: 'rgba(239, 68, 68, 0.10)' }
    ];

    var NETWORK = [
        { border: 'rgba(34, 197, 94, 0.9)', bg: 'rgba(34, 197, 94, 0.10)' },
        { border: 'rgba(14, 165, 233, 0.9)', bg: 'rgba(14, 165, 233, 0.10)' },
        { border: 'rgba(239, 68, 68, 0.9)', bg: 'rgba(239, 68, 68, 0.15)' }
    ];

    function colorAt(palette, index) {
        if (!Array.isArray(palette) || palette.length === 0) {
            throw new Error('Chart color palette is empty.');
        }

        return palette[index % palette.length];
    }

    window.GRM = window.GRM || {};

    window.GRM.ChartColors = {
        GPU_COLORS: GPU_COLORS,
        LOADAVG: LOADAVG,
        MEM: MEM,
        NETWORK: NETWORK,
        colorAt: colorAt
    };

})();
