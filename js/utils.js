// Utility functions for handling geographic coordinates and grid calculations

// Function to convert kilometers to degrees latitude/longitude
function kmToDegrees(km, centerLat) {
    // Earth's radius in km at the equator
    const earthRadius = 6371;

    const latDegrees = km / 111.32;

    const latRadians = centerLat * (Math.PI / 180);
    const lonDegrees = km / (111.32 * Math.cos(latRadians));

    return { lat: latDegrees, lon: lonDegrees };
}

// Function to convert degrees to kilometers
function degreesToKm(lat, lon, centerLat) {
    const latKm = lat * 111.32; // 1 degree latitude is approximately 111.32 km

    const latRadians = centerLat * (Math.PI / 180);
    const lonKm = lon * (111.32 * Math.cos(latRadians));

    return { latKm, lonKm };
}

// Function to calculate rectangle bounds from origin and extents
function calculateBoundsFromOriginAndExtents(originLat, originLon, extentX, extentY) {
    // Convert extents from kilometers to degrees
    const extentsDegrees = kmToDegrees(extentX / 2, originLat);
    const extentsDegreesY = kmToDegrees(extentY / 2, originLat);

    // Calculate southwest and northeast corners
    const swLat = originLat - extentsDegreesY.lat;
    const swLon = originLon - extentsDegrees.lon;
    const neLat = originLat + extentsDegreesY.lat;
    const neLon = originLon + extentsDegrees.lon;

    return [
        [swLat, swLon], // Southwest corner
        [neLat, neLon]  // Northeast corner
    ];
}


/**
 * Calculate the angle in degrees between two vectors formed by three points.
 * The vectors are (p1 - center) and (p2 - center).
 * The angle is measured from the vector (center to p1) to the vector (center to p2).
 *
 * @param {{lat: number, lon: number}} center - The common point (vertex) of the two vectors.
 * @param {{lat: number, lon: number}} p1 - The end point of the first vector.
 * @param {{lat: number, lon: number}} p2 - The end point of the second vector.
 * @returns {number} The angle in degrees. Positive values indicate a clockwise
 *                   angle from vector (center-p1) to vector (center-p2).
 */
// Calculate angle between three points (used for rotation)
function calculateAngle(center, p1, p2) {
    const angle1 = Math.atan2(p1.lat - center.lat, p1.lon - center.lon);
    const angle2 = Math.atan2(p2.lat - center.lat, p2.lon - center.lon);
    return -((angle2 - angle1) * 180 / Math.PI); // Negated for clockwise convention
}

// Helper function to rotate a point around a center point
function rotatePoint(point, centerPt, angleRad) {
    const x = point.x - centerPt.x;
    const y = point.y - centerPt.y;
    const rotatedX = x * Math.cos(angleRad) - y * Math.sin(angleRad);
    const rotatedY = x * Math.sin(angleRad) + y * Math.cos(angleRad);
    return L.point(centerPt.x + rotatedX, centerPt.y + rotatedY);
}

// Helper function to unrotate a point around a center point (inverse of rotatePoint)
function unrotatePoint(point, centerPt, angleRad) {
    const x = point.x - centerPt.x;
    const y = point.y - centerPt.y;
    const unrotatedX = x * Math.cos(-angleRad) - y * Math.sin(-angleRad);
    const unrotatedY = x * Math.sin(-angleRad) + y * Math.cos(-angleRad);
    return L.point(centerPt.x + unrotatedX, centerPt.y + unrotatedY);
}
