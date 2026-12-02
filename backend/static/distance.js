window.formatMiles = (() => {
  const miles = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 });
  return (meters) => {
    const value = meters / 1609.344;
    if (value > 0 && value < 0.005) return '<0.01 mi';
    return miles.format(value) + ' mi';
  };
})();
