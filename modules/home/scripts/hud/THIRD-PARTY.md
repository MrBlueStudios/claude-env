# Third-party code in this folder

`force-graph.min.js` is force-graph 1.52.1 by Vasco Asturiano, MIT licence (text in `LICENSE`).
Source: https://github.com/vasturiano/force-graph (npm: force-graph@1.52.1, dist/force-graph.min.js).
It is a bundle, so these direct dependencies are inside it, every one under a licence that allows
commercial use:

| package | licence |
| --- | --- |
| kapsule, accessor-fn, float-tooltip, index-array-by, canvas-color-tracker, bezier-js, lodash-es, @tweenjs/tween.js, d3-force-3d, d3-binarytree, d3-octree | MIT |
| d3-array, d3-drag, d3-zoom, d3-selection, d3-scale, d3-scale-chromatic, d3-color, d3-interpolate, d3-time, d3-time-format, d3-format, d3-timer, d3-dispatch, d3-quadtree, d3-path | ISC (Mike Bostock) |
| d3-ease | BSD-3-Clause |

d3-scale-chromatic also carries the ColorBrewer colour schemes under the Apache-2.0 licence
(Cynthia Brewer, Mark Harrower, Penn State). Licence texts: each package's own LICENSE in its npm
tarball; the MIT text of force-graph itself is `LICENSE` here.

The minified file contains no network calls (its only URLs are XML namespaces and a comment).
