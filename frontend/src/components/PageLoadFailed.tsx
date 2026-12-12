/** Shown when a page's code still won't load after a reload (see lazyPages). */
export default function PageLoadFailed() {
  return (
    <div className="page-loading" role="alert">
      <p>This page didn't load. Check your connection and try again.</p>
      <button type="button" className="btn btn-primary" onClick={() => window.location.reload()}>
        Try again
      </button>
    </div>
  );
}
