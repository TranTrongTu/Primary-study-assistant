import { lazy } from "react";

const RELOADED_KEY = "page-chunk-reloaded";

// After a new deploy, a tab opened earlier still asks for the old page files, which
// no longer exist. Reload once to get the new ones; a second failure is a real error
// (offline, server down) and is shown instead of reloading forever.
export const lazyPage = (load, exportName) =>
  lazy(() =>
    load().then(
      (module) => {
        sessionStorage.removeItem(RELOADED_KEY);
        return { default: module[exportName] };
      },
      (error) => {
        if (!sessionStorage.getItem(RELOADED_KEY)) {
          sessionStorage.setItem(RELOADED_KEY, "1");
          window.location.reload();
          return new Promise(() => {}); // the page is going away
        }
        throw error;
      },
    ),
  );
