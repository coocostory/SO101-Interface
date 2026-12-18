# Development

## Python tests

With the virtual environment from the [quick start](../README.md#try-it-without-a-robot) active, run the two suites from the repository root.

```sh
python -m unittest discover -s ruasim -t . -v
python -m unittest discover -s tests -v
```

The first suite exercises the MuJoCo scene and motion logic. The second uses synthetic calibration, mocked camera input, and an in-memory motor bus. Neither suite needs a follower or a local settings file.

## Browser tests

Use Node.js 22 or newer. Keep the Python environment active for the simulator test.

```sh
npm ci
npx playwright install chromium
npm test
```

The live UI test intercepts network requests and emulates the camera and control stream. For an existing Chromium executable, set `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH`. See the [simulation guide](simulator.md) for the optional scripted sequence.

## Viewer assets

The browser uses the bundled `axis/model/so101-lite.bin`. To regenerate it after changing the model, install the npm development dependencies above and run the following commands from the project root.

```sh
python axis/build_model.py
python axis/build_lite.py
```

The first step writes an intermediate mesh file ignored by Git. The second step calls the local meshoptimizer package with Node.js. See [third-party notices](../THIRD_PARTY.md).
