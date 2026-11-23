from saas.application.dtos import RenderServicesRequest, ServiceUnit
from saas.application.ports import CellCatalogPort, ServiceUnitWriterPort


class RenderServices:
    def __init__(self, cells: CellCatalogPort, writer: ServiceUnitWriterPort):
        self._cells = cells
        self._writer = writer

    def execute(self, request: RenderServicesRequest) -> tuple[str, ...]:
        if request.target not in ('systemd', 'windows'):
            raise ValueError('service definitions target systemd or Windows')
        cell = self._cells.load().get(request.cell)
        if not cell.services:
            raise ValueError(f'cell {cell.name} has no services to render')
        units = tuple(ServiceUnit(f'smb-{cell.name}-{service.name}', service.run, service.continuous,
                                  service.at, service.every_minutes, service.interval_seconds)
                      for service in cell.services)
        return self._writer.write(request, units)
