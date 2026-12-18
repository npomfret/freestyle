# Keep planned interruptions quiet for Freestyle

The normal `scripts/deploy.sh` path builds a revision-tagged image and
recreates the application. Check individual package operations such as
`deploy:up` and the host procedures for paths that bypass the wrapper.

Use [deployment](../docs/deployment.md) and its linked estate procedure.
Keep the unit mapping beside the deployment entry point and document manual
operations through the same mapping. Check existing orchestration first so
only one caller owns the window for a given operation.

## Acceptance

- After read-only preflight, open the exact unit and environment window as
  the first effect. Use the expected duration plus margin and a release or
  task reference. A failed start must stop the operation before disruption.
- Cover any application alert sender for the same period. Preserve unrelated
  alerts. Include applicable rollback, restore, migration and manual stop paths.
- Use `freestyle` in production. Check the actual image identity, health
  and served bundle before ending the window. Include the corrective
  redeploy path and keep status and log reads outside maintenance.
- End the window after verified health. Preserve the original failure and
  surface any cleanup error. On unresolved failure let the window expire or
  end it early for attention. Never extend it to hide a failed change.
- Exercise the actual entry points with fake remote calls. Prove ordering,
  target isolation, denied start, failed acceptance, recovery and failed end.
  Check that dry runs leave monitoring and services untouched. Record evidence
  and update the operator procedure before closing.
