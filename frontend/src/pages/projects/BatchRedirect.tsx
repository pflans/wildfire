import { Navigate, useParams } from "react-router";

/** Projects were called batches; old /batches links open the same page. */
export function BatchRedirect() {
  const { id } = useParams();
  return <Navigate to={id ? `/projects/${id}` : "/projects"} replace />;
}
