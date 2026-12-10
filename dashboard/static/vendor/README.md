# Dashboard vendor libraries

These browser builds are pinned and served locally so the dashboard works without a CDN:

- `chart.umd.min.js` — Chart.js 4.5.1 (MIT; see `CHARTJS-LICENSE.md`)
- `chartjs-chart-matrix.min.js` — chartjs-chart-matrix 2.0.1 (MIT; see `MATRIX-LICENSE`)

The matrix extension's 2.x release supports Chart.js 3 and 4. Keep the script order in
`dashboard/templates/index.html`: Chart.js first, then the matrix extension, then
`dashboard/static/js/thermal_matrix.js`.

The source packages were installed from npm to retrieve their official distribution builds;
the application itself has no npm build step or runtime network dependency.
