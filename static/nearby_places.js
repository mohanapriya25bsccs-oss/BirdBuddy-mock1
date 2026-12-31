(() => {
  const dataElement = document.querySelector("#nearby-map-data");
  const mapElement = document.querySelector("#nearby-map");
  const mapStatus = document.querySelector("[data-map-status]");

  if (!dataElement || !mapElement || !mapStatus) return;

  const showMapError = (message) => {
    mapStatus.textContent = `${message} The nearby place list is still available.`;
  };

  let mapData;
  try {
    mapData = JSON.parse(dataElement.textContent);
  } catch (_error) {
    showMapError("The map data could not be read.");
    return;
  }

  const initializeMap = () => {
    if (!window.L) {
      showMapError("The Leaflet map library could not be loaded.");
      return;
    }

    try {
      const map = window.L.map(mapElement, { scrollWheelZoom: false }).setView(
        [mapData.latitude, mapData.longitude],
        13,
      );
      const tiles = window.L.tileLayer(
        "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",
        {
          attribution:
            '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>',
          maxZoom: 19,
        },
      );
      let tileErrorReported = false;
      tiles.on("tileerror", () => {
        if (tileErrorReported) return;
        tileErrorReported = true;
        showMapError("OpenStreetMap map tiles could not be loaded.");
      });
      tiles.on("load", () => {
        if (!tileErrorReported) mapStatus.textContent = "Map tiles loaded.";
      });
      tiles.addTo(map);

      const markers = [
        window.L.circleMarker([mapData.latitude, mapData.longitude], {
          radius: 8,
          color: "#315f43",
          fillColor: "#e9f0e9",
          fillOpacity: 1,
          weight: 3,
        })
          .bindPopup("Your chosen search location")
          .addTo(map),
      ];

      for (const place of mapData.places) {
        const marker = window.L.marker([place.latitude, place.longitude]);
        const popup = document.createElement("div");
        const name = document.createElement("strong");
        const details = document.createElement("p");
        name.textContent = place.name;
        details.textContent = `${place.category} · ${place.distance_km.toFixed(1)} km away`;
        popup.append(name, details);
        marker.bindPopup(popup).addTo(map);
        markers.push(marker);
      }

      if (markers.length > 1) {
        map.fitBounds(
          window.L.featureGroup(markers).getBounds().pad(0.15),
          { maxZoom: 13 },
        );
      }
    } catch (_error) {
      showMapError("The map could not be displayed.");
    }
  };

  const leafletStylesheet = document.createElement("link");
  leafletStylesheet.rel = "stylesheet";
  leafletStylesheet.href = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css";
  leafletStylesheet.integrity = "sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=";
  leafletStylesheet.crossOrigin = "anonymous";
  leafletStylesheet.onload = () => {
    const leafletScript = document.createElement("script");
    leafletScript.src = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js";
    leafletScript.integrity = "sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=";
    leafletScript.crossOrigin = "anonymous";
    leafletScript.onload = initializeMap;
    leafletScript.onerror = () =>
      showMapError("The Leaflet map library could not be loaded.");
    document.head.append(leafletScript);
  };
  leafletStylesheet.onerror = () =>
    showMapError("Leaflet map styles could not be loaded.");
  document.head.append(leafletStylesheet);
})();
