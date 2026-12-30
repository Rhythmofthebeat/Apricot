# vendor/

`simli-client.bundle.js` - the Simli browser SDK (npm `simli-client` 3.2.1, MIT licence) bundled
with its dependencies (livekit-client etc., Apache-2.0/MIT) into one file, because this app has no
JavaScript build step. Exposes `window.SimliBundle = { SimliClient, LogLevel }`.

Rebuild: in an empty folder, `npm i simli-client esbuild`, make entry.js:
  import { SimliClient, LogLevel } from "simli-client"; window.SimliBundle = { SimliClient, LogLevel };
then `esbuild entry.js --bundle --minify --format=iife --target=es2020 --legal-comments=none --outfile=simli-client.bundle.js`
