from pydantic import BaseModel


class PeerGroupCreate(BaseModel):
    name: str
    description: str | None = None


class PeerGroupUpdate(BaseModel):
    name: str | None = None
    description: str | None = None


class PeerGroupResponse(BaseModel):
    id: int
    name: str
    description: str | None
    member_count: int = 0
    org_id: int = 1

    model_config = {"from_attributes": True}


class AddMembersRequest(BaseModel):
    peer_ids: list[int]


class GroupMemberResponse(BaseModel):
    peer_id: int
    peer_name: str
    peer_type: str
    assigned_ip: str


class GroupNetworkAssignment(BaseModel):
    id: int
    network_id: int
    network_name: str
    subnet: str
    network_type: str
    action: str
    posture_check_ids: list[int] = []  # allow only: the device must pass every one

    model_config = {"from_attributes": True}


class GroupNetworkAssignmentCreate(BaseModel):
    network_id: int
    action: str = "allow"  # 'allow' or 'deny'
    posture_check_ids: list[int] = []  # allow only
