/** Error state per DESIGN.md §5: negative inset edge, one-line cause, raw detail in mono. */
export default function ErrorBox({ message, detail }: { message: string; detail?: string }) {
  return (
    <div className="error-box" role="alert">
      {message}
      {detail && <span className="detail">{detail}</span>}
    </div>
  );
}
