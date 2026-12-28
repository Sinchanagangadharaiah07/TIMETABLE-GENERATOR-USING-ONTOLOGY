const devServerUtils = require('react-dev-utils/WebpackDevServerUtils');
const originalPrepareUrls = devServerUtils.prepareUrls;
const WebpackDevServer = require('webpack-dev-server');
const originalStartCallback = WebpackDevServer.prototype.startCallback;
let localFrontendUrl;

// Keep the initial CRA compile within the memory budget used by this project.
// React Fast Refresh is convenient during editing, but its extra webpack plugin
// adds avoidable memory pressure to the large dashboard bundle.
if (process.env.FAST_REFRESH == null) {
  process.env.FAST_REFRESH = 'false';
}

// CRA derives allowedHosts from the machine's LAN IPv4 address. In isolated
// or loopback-only environments that address is undefined, which makes
// webpack-dev-server reject its configuration. Use localhost as the fallback
// while keeping CRA's host check enabled.
devServerUtils.prepareUrls = (protocol, host, port, pathname) => {
  const urls = originalPrepareUrls(protocol, host, port, pathname);
  if (!urls.lanUrlForConfig) {
    const explicitHost = host && !['0.0.0.0', '::'].includes(host) ? host : 'localhost';
    urls.lanUrlForConfig = explicitHost;
  }
  localFrontendUrl = urls.localUrlForBrowser;
  return urls;
};

WebpackDevServer.prototype.startCallback = function (callback) {
  return originalStartCallback.call(this, (error) => {
    if (!error && localFrontendUrl) {
      console.log(`Frontend URL: ${localFrontendUrl}`);
    }
    if (callback) callback(error);
  });
};

require('react-scripts/scripts/start');
