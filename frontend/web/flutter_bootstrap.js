{{flutter_js}}
{{flutter_build_config}}

// Flutter substitutes a fresh value for each build. A separate query key also
// bypasses legacy Flutter workers that strip only ?v= from their cache keys.
const policyAppBuild = {{flutter_service_worker_version}} ?? Date.now().toString(36);
for (const build of _flutter.buildConfig.builds) {
  if (build.mainJsPath) {
    build.mainJsPath += (build.mainJsPath.includes('?') ? '&' : '?')
        + 'kdbd_build=' + encodeURIComponent(policyAppBuild);
  }
}

_flutter.loader.load({
  serviceWorkerSettings: {serviceWorkerVersion: policyAppBuild},
});
