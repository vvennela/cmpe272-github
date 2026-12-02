// Only admin pages load employee coordinates. All dots are painted on one canvas overlay:
// one map marker per employee (Data-layer symbols) becomes ~1,000 DOM nodes on vector maps,
// and the browser has to move every one of them on each frame of a zoom or pan.
class EmployeeMapLayer {
  constructor(map, label) {
    this.map = map;
    this.label = label;
    this.points = [];
    this.revision = 0;
    this.color = getComputedStyle(label).getPropertyValue('--employee-dot').trim() || '#8640b5';
    this.overlay = new google.maps.OverlayView();
    this.overlay.onAdd = () => {
      this.canvas = document.createElement('canvas');
      Object.assign(this.canvas.style, { position: 'absolute', pointerEvents: 'none' });
      this.overlay.getPanes().overlayLayer.append(this.canvas);
    };
    this.overlay.onRemove = () => this.canvas?.remove();
    // Called after zoom changes; 'idle' repaints areas newly revealed by panning.
    this.overlay.draw = () => this.draw();
    this.idleListener = map.addListener('idle', () => this.draw());
    this.overlay.setMap(map);
  }

  draw() {
    const projection = this.overlay.getProjection?.();
    if (!projection || !this.canvas) return;
    const width = this.map.getDiv().clientWidth;
    const height = this.map.getDiv().clientHeight;
    const ratio = window.devicePixelRatio || 1;
    // The overlay pane shifts while panning; pin the canvas to the visible map's top-left corner.
    const corner = projection.fromLatLngToDivPixel(projection.fromContainerPixelToLatLng(new google.maps.Point(0, 0)));
    Object.assign(this.canvas.style, { left: `${corner.x}px`, top: `${corner.y}px`, width: `${width}px`, height: `${height}px` });
    this.canvas.width = Math.round(width * ratio);
    this.canvas.height = Math.round(height * ratio);
    const context = this.canvas.getContext('2d');
    if (!context) return;
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    const selected = this.selectedHub;
    if (selected == null) {
      this.paintPoints(context, projection, this.points, width, height, 0.9);
    } else {
      this.paintPoints(context, projection, this.points.filter(p => p.hubId === selected), width, height, 1);
    }
  }

  paintPoints(context, projection, points, width, height, opacity) {
    context.beginPath();
    for (const point of points) {
      const pixel = projection.fromLatLngToContainerPixel(new google.maps.LatLng(point.lat, point.lng));
      if (pixel.x < -4 || pixel.y < -4 || pixel.x > width + 4 || pixel.y > height + 4) continue;
      context.moveTo(pixel.x + 3.5, pixel.y);
      context.arc(pixel.x, pixel.y, 3.5, 0, Math.PI * 2);
    }
    context.globalAlpha = opacity;
    context.fillStyle = this.color;
    context.fill();
    context.lineWidth = 1;
    context.strokeStyle = '#fff';
    context.stroke();
  }

  async refresh() {
    const revision = ++this.revision;
    let points = [];
    let message;
    try {
      const response = await fetch('/api/admin/employee-locations', { cache: 'no-store' });
      if (!response.ok) throw new Error();
      points = (await response.json()).locations;
      message = `${points.length.toLocaleString()} employee ${points.length === 1 ? 'location' : 'locations'}`;
    } catch {
      message = 'Employee locations unavailable';
    }
    if (revision !== this.revision) return;
    this.label.textContent = message;
    this.points = points;
    this.draw();
  }
}
