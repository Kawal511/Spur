import { Link } from "react-router-dom";
import { Title } from "../components/ui";

export function NotFound() {
  return (
    <>
      <Title>This page does not exist</Title>
      <p className="dim" style={{ margin: "8px 0 20px" }}>The address may be wrong, or the page has moved.</p>
      <Link className="btn main" to="/">Go to Home</Link>
    </>
  );
}
